"""Score retrieval on the public corpus in evaluation/v2."""

import json
import math
import os
import sys
from pathlib import Path
from statistics import fmean, median, quantiles

import django
from django.conf import settings

from scripts.evaluate_retrieval import (
    LANGUAGES,
    RERANKED,
    check_baseline,
    evaluate,
    start_evaluation,
    write_report,
)

DATA = Path(__file__).resolve().parents[1] / "evaluation" / "v2"
METRICS = ("recall@1", "recall@3", "recall@5", "mrr@5", "ndcg@5")
K = 5


def discount(rank: int) -> float:
    return 1 / math.log2(rank + 1)


def score(relevant: list[str], ranked: list[str]) -> dict[str, float]:
    """A page counts once, at its best rank. Its other chunks still take up positions."""
    ranks = [ranked.index(page) + 1 for page in relevant if page in ranked[:K]]
    recall = {f"recall@{k}": sum(rank <= k for rank in ranks) / len(relevant) for k in (1, 3, 5)}
    ideal = range(1, min(len(relevant), K) + 1)
    return {
        **recall,
        "mrr@5": 1 / min(ranks) if ranks else 0.0,
        "ndcg@5": sum(map(discount, ranks)) / sum(map(discount, ideal)),
    }


def misled(row: dict, mode: str) -> bool:
    """Whether the labelled near miss outranks every page that answers the question."""
    labelled = {row["near_miss"], *row["pages"]}
    first = next((page for page in row["ranked"][mode] if page in labelled), None)
    return first == row["near_miss"]


def count_empty(rows: list[dict], modes: tuple[str, ...]) -> dict[str, int]:
    return {mode: sum(not row["ranked"][mode] for row in rows) for mode in modes}


def summarize(rows: list[dict], modes: tuple[str, ...]) -> dict:
    summary = {}
    for group in ("all", *LANGUAGES):
        subset = [row for row in rows if group in ("all", row["lang"])]
        answerable = [row for row in subset if row["pages"]]
        unanswerable = [row for row in subset if not row["pages"]]
        scores = {}
        for mode in modes:
            results = [score(row["pages"], row["ranked"][mode]) for row in answerable]
            scores[mode] = {
                metric: round(fmean(result[metric] for result in results), 4) for metric in METRICS
            }
        summary[group] = {
            "queries": len(answerable),
            "scores": scores,
            "near_miss_first": {
                mode: sum(misled(row, mode) for row in answerable) for mode in modes
            },
            "no_hits": count_empty(answerable, modes),
            "unanswerable": {
                "queries": len(unanswerable),
                "no_hits": count_empty(unanswerable, modes),
            },
        }
    return summary


def latency(rows: list[dict]) -> dict:
    """Milliseconds per question. The first one also loads the models, so leave it out."""
    result = {}
    for step in rows[0]["seconds"]:
        values = [row["seconds"][step] * 1000 for row in rows[1:]]
        result[step] = {"p50": round(median(values)), "p95": round(quantiles(values, n=20)[-1])}
    return result


def runner() -> dict:
    """Latency and int8 scores depend on the CPU of the CI runner."""
    import resource

    info = Path("/proc/cpuinfo").read_text()
    return {
        "cpu": info.split("model name", 1)[1].split(":", 1)[1].split("\n", 1)[0].strip(),
        "peak_rss_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024,
    }


def main(split: str) -> None:
    modes = start_evaluation()
    raw = (DATA / f"{split}.json").read_bytes()
    corpus = json.loads(raw)
    documents = {
        title: [page["text"] for page in document["pages"]]
        for title, document in corpus["documents"].items()
    }
    questions = [
        {
            "id": question["id"],
            "lang": question["lang"],
            "query": question["query"],
            "pages": list(question["evidence"]),
            "near_miss": question["near_miss"],
        }
        for question in corpus["questions"]
    ]
    details = {}
    if RERANKED in modes:
        details["rerank_candidates"] = settings.CHAT_RERANK_CANDIDATES
    rows = evaluate(documents, questions, K, **details)
    details |= {"latency_ms": latency(rows), **runner()}
    for row in rows:
        del row["seconds"]
    name = f"retrieval-v2-{split}.json"
    report = write_report(name, raw, K, summarize(rows, modes), rows, **details)
    if split == "dev":
        check_baseline(report, json.loads((DATA / "dev-results.json").read_bytes()), METRICS)


if __name__ == "__main__":
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")
    django.setup()
    main(sys.argv[1])
