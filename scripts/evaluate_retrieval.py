"""Compare the three retrieval modes on the same pages, without an LLM."""

import hashlib
import json
import math
import os
from operator import itemgetter
from pathlib import Path
from statistics import fmean

import django
from django.conf import settings
from django.db import transaction

from apps.chat.ranking import HYBRID_MODE, MODES, RetrievedChunk

CORPUS = Path(__file__).resolve().parents[1] / "evaluation" / "corpus.json"
BASELINE = CORPUS.with_name("baseline.json")
LANGUAGES = ("en", "fa")
RERANKED = "hybrid_reranked"
RERANKER = "BAAI/bge-reranker-v2-m3-int8"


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


def rerank(query: str, hits: list[RetrievedChunk], encoder) -> list[RetrievedChunk]:
    if len(hits) < 2:
        return hits
    scores = encoder.rerank(query, [hit.content for hit in hits], batch_size=4)
    pairs = list(zip(hits, scores, strict=True))
    if not all(math.isfinite(score) for _, score in pairs):
        raise ValueError("The cross-encoder returned a non-finite score")
    # Python's stable sort preserves the fusion order for tied scores.
    return [hit for hit, _ in sorted(pairs, key=itemgetter(1), reverse=True)]


def page_ids(hits: list[RetrievedChunk]) -> list[str]:
    return [f"{hit.document_title}:{hit.page}" for hit in hits]


def evaluate(
    documents: dict[str, list[str]], questions: list[dict], k: int, encoder=None
) -> list[dict]:
    from django.contrib.auth import get_user_model

    from apps.chat.retrieval import retrieve
    from apps.documents.extraction import normalize_whitespace
    from apps.documents.models import Chunk, Document
    from apps.documents.services import build_chunks

    rows = []
    with transaction.atomic():
        owner = get_user_model().objects.create_user("retrieval-eval", email="eval@example.invalid")
        for title, texts in documents.items():
            document = Document.objects.create(
                owner=owner,
                title=title,
                file=title,
                original_filename=title,
                size_bytes=sum(len(text.encode()) for text in texts),
                status=Document.Status.READY,
            )
            pages = [(n, normalize_whitespace(text)) for n, text in enumerate(texts, 1)]
            Chunk.objects.bulk_create(build_chunks(document, pages))

        for question in questions:
            ranked = {}
            for mode in MODES:
                hits = retrieve(owner, question["query"], top_k=k, mode=mode)
                ranked[mode] = page_ids(hits)
                if mode == HYBRID_MODE and encoder is not None:
                    ranked[RERANKED] = page_ids(rerank(question["query"], hits, encoder))
            rows.append({**question, "ranked": ranked})
        transaction.set_rollback(True)
    return rows


def check_baseline(report: dict, baseline: dict) -> None:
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
            for metric in ("recall", "mrr"):
                value = current["scores"][mode][metric]
                floor = previous["scores"][mode][metric]
                if value < floor:
                    regressions.append(f"{group}/{mode}/{metric}: {value} < {floor}")
    if regressions:
        raise ValueError("Retrieval regressions:\n" + "\n".join(regressions))


def main() -> None:
    if os.environ.get("GITHUB_ACTIONS") != "true" or settings.EMBEDDING_PROVIDER != "local":
        raise SystemExit("Retrieval evaluation requires FastEmbed on GitHub Actions.")
    raw = CORPUS.read_bytes()
    corpus = json.loads(raw)
    validate_corpus(**corpus)
    k = settings.RETRIEVAL_TOP_K
    env = os.environ
    encoder = None
    modes = MODES
    if env.get("COMPARE_RERANKER") == "true":
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        encoder = TextCrossEncoder(
            model_name=RERANKER, cache_dir=env["RERANKER_CACHE_DIR"], threads=2
        )
        modes = (*MODES, RERANKED)
    rows = evaluate(**corpus, k=k, encoder=encoder)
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
        "summary": summarize(rows, k, modes),
        "queries": rows,
    }
    if encoder is not None:
        report["reranker"] = RERANKER
    output = Path(env["RUNNER_TEMP"]) / "retrieval.json"
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    check_baseline(report, json.loads(BASELINE.read_bytes()))


if __name__ == "__main__":
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")
    django.setup()
    main()
