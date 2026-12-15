"""Retrieval results and pure rank fusion. No Django or model initialization."""

from collections import defaultdict
from dataclasses import dataclass, replace

VECTOR_MODE = "vector"
KEYWORD_MODE = "keyword"
HYBRID_MODE = "hybrid"
MODES = (VECTOR_MODE, KEYWORD_MODE, HYBRID_MODE)


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: int
    document_id: int
    document_title: str
    chunk_index: int
    content: str
    score: float  # vector mode: cosine similarity in [-1, 1]; keyword mode: FTS rank >= 0
    match: str = VECTOR_MODE  # which signal matched: "vector", "keyword" or "both"
    page: int | None = None  # 1-based source page; None = chunk predates page tracking


def fuse_rankings(
    rankings: list[list[RetrievedChunk]], *, top_k: int, k: int
) -> list[RetrievedChunk]:
    """Reciprocal Rank Fusion over chunk ids; deterministic on ties (by id).

    score(chunk) = sum over rankings of 1 / (k + rank), with `k` damping the
    head ranks. Sort unrounded weights before truncation. The public score
    is a ranking weight, not a probability that the passage answers the query.
    """
    weights: dict[int, float] = defaultdict(float)
    best: dict[int, RetrievedChunk] = {}
    signals: dict[int, set[str]] = defaultdict(set)
    for ranking in rankings:
        for rank, chunk in enumerate(ranking, start=1):
            weights[chunk.chunk_id] += 1.0 / (k + rank)
            signals[chunk.chunk_id].add(chunk.match)
            best.setdefault(chunk.chunk_id, chunk)

    fused_ids = sorted(weights, key=lambda cid: (-weights[cid], cid))[:top_k]
    fused = []
    for chunk_id in fused_ids:
        hit = best[chunk_id]
        match = "both" if len(signals[chunk_id]) > 1 else next(iter(signals[chunk_id]))
        fused.append(replace(hit, score=round(weights[chunk_id], 6), match=match))
    return fused
