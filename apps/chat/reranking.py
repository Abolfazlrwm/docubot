import math
import threading
from functools import lru_cache
from operator import itemgetter

from django.conf import settings

from apps.chat.ranking import RetrievedChunk

RERANKER = "BAAI/bge-reranker-v2-m3-int8"
_load_lock = threading.Lock()


class RerankingError(Exception):
    """The original candidates are still usable."""


@lru_cache(maxsize=1)
def _load_encoder(cache_dir: str | None):
    from fastembed.rerank.cross_encoder import TextCrossEncoder

    return TextCrossEncoder(
        model_name=RERANKER, cache_dir=cache_dir, threads=2, local_files_only=True
    )


def rerank(query: str, hits: list[RetrievedChunk]) -> list[RetrievedChunk]:
    if len(hits) < 2:
        return hits
    texts = [hit.content for hit in hits]
    try:
        # lru_cache alone can load the weights twice on concurrent first requests.
        with _load_lock:
            encoder = _load_encoder(settings.RERANKER_CACHE_DIR or None)
        # Batches pad short passages, which is slower on a CPU. With int8 weights they
        # also let one passage affect another's score.
        scores = [float(score) for score in encoder.rerank(query, texts, batch_size=1)]
    except Exception as exc:
        raise RerankingError(f"Cross-encoder failed ({type(exc).__name__})") from exc

    if len(scores) != len(hits) or not all(math.isfinite(score) for score in scores):
        raise RerankingError("Cross-encoder returned invalid scores")
    # Keep the original retrieval score on each source. Ties retain the fusion order.
    pairs = zip(hits, scores, strict=True)
    return [hit for hit, _ in sorted(pairs, key=itemgetter(1), reverse=True)]
