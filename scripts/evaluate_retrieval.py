"""Compare the three retrieval modes on the same pages, without an LLM."""

import hashlib
import json
import os
import time
from collections import Counter
from pathlib import Path
from statistics import fmean

import django
from django.conf import settings
from django.db import transaction

from apps.chat.ranking import HYBRID_MODE, MODES, RetrievedChunk
from apps.chat.reranking import RERANKER, rerank

CORPUS = Path(__file__).resolve().parents[1] / "evaluation" / "corpus.json"
BASELINE = CORPUS.with_name("baseline.json")
LANGUAGES = ("en", "fa")
RERANKED = "hybrid_reranked"


def validate_corpus(documents: dict[str, list[str]], questions: list[dict]) -> None:
    pages = set()
    for title, texts in documents.items():
        if not title or ":" in title or not isinstance(texts, list) or not texts:
            raise ValueError(f"Invalid document: {title}")
        for number, text in enumerate(texts, 1):
            if not text.strip():
                raise ValueError(f"Empty page: {title}:{number}")
            pages.add(f"{title}:{number}")

    if {q["lang"] for q in questions} != set(LANGUAGES):
        raise ValueError("Expected English and Persian queries")
    seen = set()
    for question in questions:
        query = question["query"].strip().casefold()
        if not query or query in seen:
            raise ValueError(f"Empty or repeated query: {query}")
        seen.add(query)
        labels = question["pages"]
        if not labels or len(set(labels)) != len(labels) or not pages.issuperset(labels):
            raise ValueError(f"Invalid relevant pages for {query}: {labels}")


def score_pages(expected: list[str], ranked: list[str], k: int) -> tuple[float, float]:
    """Duplicates consume rank positions but can only earn recall once per page."""
    relevant = set(expected)
    top = ranked[:k]
    recall = len(relevant.intersection(top)) / len(relevant)
    reciprocal = next((1 / rank for rank, page in enumerate(top, 1) if page in relevant), 0.0)
    return recall, reciprocal


def summarize(rows: list[dict], k: int, modes: tuple[str, ...] = MODES) -> dict:
    summary = {}
    for group in ("all", *LANGUAGES):
        subset = [row for row in rows if group == "all" or row["lang"] == group]
        scores = {}
        for mode in modes:
            per_query = [score_pages(q["pages"], q["ranked"][mode], k) for q in subset]
            recall, reciprocal = zip(*per_query, strict=True)
            scores[mode] = {"recall": fmean(recall), "mrr": fmean(reciprocal)}
        summary[group] = {"queries": len(subset), "scores": scores}
    return summary


def page_ids(hits: list[RetrievedChunk]) -> list[str]:
    return [f"{hit.document_title}:{hit.page}" for hit in hits]


def index_documents(documents: dict[str, list[str]]):
    """Store the pages as the ready documents of a new user."""
    from django.contrib.auth import get_user_model

    from apps.documents.extraction import normalize_text
    from apps.documents.models import Chunk, Document
    from apps.documents.services import build_chunks

    owner = get_user_model().objects.create_user("evaluation", email="eval@example.invalid")
    for title, texts in documents.items():
        document = Document.objects.create(
            owner=owner,
            title=title,
            file=title,
            original_filename=title,
            size_bytes=sum(len(text.encode()) for text in texts),
            status=Document.Status.READY,
        )
        pages = [(n, normalize_text(text)) for n, text in enumerate(texts, 1)]
        Chunk.objects.bulk_create(build_chunks(document, pages))
    return owner


def evaluate(
    documents: dict[str, list[str]], questions: list[dict], k: int, *, rerank_candidates: int = 0
) -> list[dict]:
    from apps.chat.retrieval import retrieve

    rows = []
    with transaction.atomic():
        owner = index_documents(documents)
        for question in questions:
            query = question["query"]
            ranked, elapsed = {}, {}
            for mode in MODES:
                started = time.perf_counter()
                ranked[mode] = page_ids(retrieve(owner, query, top_k=k, mode=mode))
                elapsed[mode] = time.perf_counter() - started
            if rerank_candidates:
                hits = retrieve(owner, query, top_k=rerank_candidates, mode=HYBRID_MODE)
                started = time.perf_counter()
                ranked[RERANKED] = page_ids(rerank(query, hits)[:k])
                elapsed["reranking"] = time.perf_counter() - started
            rows.append({**question, "ranked": ranked, "seconds": elapsed})
        transaction.set_rollback(True)
    return rows


def check_baseline(
    report: dict, baseline: dict, metrics: tuple[str, ...] = ("recall", "mrr")
) -> None:
    for key in ("corpus_sha256", "k", "model"):
        if report[key] != baseline[key]:
            raise ValueError(f"{key} changed. Review the rankings before replacing the baseline.")

    for row, original in zip(report["queries"], baseline["queries"], strict=True):
        if any(row[key] != original[key] for key in ("lang", "query", "pages")):
            raise ValueError("Baseline questions or page labels differ from the evaluation")

    regressions = []
    for group in ("all", *LANGUAGES):
        current = report["summary"][group]
        previous = baseline["summary"][group]
        if current["queries"] != previous["queries"]:
            raise ValueError(f"Different query counts for {group}")
        for mode in MODES:
            for metric in metrics:
                value = current["scores"][mode][metric]
                floor = previous["scores"][mode][metric]
                if value < floor:
                    regressions.append(f"{group}/{mode}/{metric}: {value} < {floor}")
    if regressions:
        raise ValueError("Retrieval regressions:\n" + "\n".join(regressions))


def check_reranking(report: dict) -> None:
    for row in report["queries"]:
        ranked = row["ranked"]
        if Counter(ranked[HYBRID_MODE]) != Counter(ranked[RERANKED]):
            raise ValueError(f"Reranking changed the candidates for {row['query']}")

    for group in ("all", *LANGUAGES):
        scores = report["summary"][group]["scores"]
        original = scores[HYBRID_MODE]
        revised = scores[RERANKED]
        if revised["recall"] != original["recall"] or revised["mrr"] < original["mrr"]:
            raise ValueError(f"Reranking regressed for {group}")
        if group == "all" and revised["mrr"] == original["mrr"]:
            raise ValueError("Reranking did not improve overall MRR")


def start_evaluation() -> tuple[str, ...]:
    """Refuse fake embeddings and return the modes this run compares."""
    if os.environ.get("GITHUB_ACTIONS") != "true" or settings.EMBEDDING_PROVIDER != "local":
        raise SystemExit("Retrieval evaluation requires FastEmbed on GitHub Actions.")
    if os.environ.get("COMPARE_RERANKER") != "true":
        return MODES
    from fastembed.rerank.cross_encoder import TextCrossEncoder

    # Populate the cache in CI, then exercise the web process's offline loader.
    cache_dir = os.environ["RERANKER_CACHE_DIR"]
    TextCrossEncoder(model_name=RERANKER, cache_dir=cache_dir, lazy_load=True)
    return (*MODES, RERANKED)


def write_report(name: str, raw: bytes, k: int, summary: dict, rows: list[dict], **details) -> dict:
    env = os.environ
    report = {
        "run": f"{env['GITHUB_SERVER_URL']}/{env['GITHUB_REPOSITORY']}/actions/runs/"
        f"{env['GITHUB_RUN_ID']}",
        "commit": env["GITHUB_SHA"],
        "corpus_sha256": hashlib.sha256(raw).hexdigest(),
        "model": settings.EMBEDDING_MODEL,
        "k": k,
        "min_score": settings.RETRIEVAL_MIN_SCORE,
        "fts": settings.FTS_CONFIG,
        "rrf_k": settings.HYBRID_RRF_K,
        "candidate_multiplier": settings.HYBRID_CANDIDATE_MULTIPLIER,
        "chunk_size": settings.CHUNK_SIZE,
        "overlap": settings.CHUNK_OVERLAP,
        **details,
        "summary": summary,
        "queries": rows,
    }
    if RERANKED in summary["all"]["scores"]:
        report["reranker"] = RERANKER
    output = Path(env["RUNNER_TEMP"]) / name
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    return report


def main() -> None:
    modes = start_evaluation()
    raw = CORPUS.read_bytes()
    corpus = json.loads(raw)
    validate_corpus(**corpus)
    k = settings.RETRIEVAL_TOP_K
    compare = RERANKED in modes
    # The first comparison reranked the same k hits. Keep it comparable.
    rows = evaluate(**corpus, k=k, rerank_candidates=k if compare else 0)
    report = write_report("retrieval.json", raw, k, summarize(rows, k, modes), rows)
    check_baseline(report, json.loads(BASELINE.read_bytes()))
    if compare:
        check_reranking(report)


if __name__ == "__main__":
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")
    django.setup()
    main()
