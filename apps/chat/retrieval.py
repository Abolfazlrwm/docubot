import functools
import math
import operator
import re

from django.conf import settings
from django.contrib.postgres.search import SearchQuery, SearchRank
from django.db import connection, transaction
from django.db.models import Case, F, QuerySet, When
from pgvector import Vector
from pgvector.django import CosineDistance

from apps.chat.keywords import content_words

# Keep the existing retrieval imports available to callers and tests.
from apps.chat.ranking import HYBRID_MODE, KEYWORD_MODE, VECTOR_MODE, RetrievedChunk
from apps.chat.ranking import MODES as MODES
from apps.chat.ranking import fuse_rankings as _rrf_fuse
from apps.common.ai.embeddings import get_embedding_provider
from apps.documents.models import Chunk, Document
from apps.documents.spelling import fold_spelling

# Chosen on the dev questions. A lower share admits passages that only have a word
# or two in common; a higher one loses matches in the original evaluation.
MIN_WORD_SHARE = 0.25
# Longer than any real question, short enough to keep the SQL expression shallow.
MAX_QUERY_WORDS = 32
# The index misses some close chunks. A longer list brings most of them back.
HNSW_OVERSAMPLING = 8
_EXPLICIT_SYNTAX = re.compile(r'"|(?:^|\s)-\w')


@functools.lru_cache(maxsize=1)
def _pgvector_version() -> tuple[int, int]:
    with connection.cursor() as cursor:
        cursor.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
        row = cursor.fetchone()
    version = row[0] if row else "0.0.0"
    match = re.match(r"(\d+)\.(\d+)", version)
    return (int(match.group(1)), int(match.group(2))) if match else (0, 0)


def _tune_hnsw_for_filtered_queries(cursor) -> None:
    """Relax HNSW so a WHERE filter can still return enough rows.

    HNSW walks the graph first and applies the SQL filter to the candidates
    afterwards, so selective filters can legitimately return fewer rows than
    requested. pgvector >= 0.8.0 fixes this with iterative scans; on older
    versions the only lever is a larger ef_search.
    """
    if _pgvector_version() >= (0, 8):
        cursor.execute("SET LOCAL hnsw.iterative_scan = %s", [settings.HNSW_ITERATIVE_SCAN])
        cursor.execute("SET LOCAL hnsw.max_scan_tuples = %s", [settings.HNSW_MAX_SCAN_TUPLES])
    else:
        cursor.execute("SET LOCAL hnsw.ef_search = %s", [settings.HNSW_EF_SEARCH])


def _base_filters(user, document_ids: list[int] | None) -> dict:
    """The WHERE clause every signal shares: only this owner's ready documents."""
    filters = {
        "document__owner": user,
        "document__status": Document.Status.READY,
    }
    if document_ids:
        filters["document_id__in"] = document_ids
    return filters


def retrieve(
    user,
    query: str,
    *,
    top_k: int | None = None,
    document_ids: list[int] | None = None,
    min_score: float | None = None,
    mode: str | None = None,
) -> list[RetrievedChunk]:
    """Return the top chunks of `user`'s ready documents for `query`.

    `mode` selects the signal; ``None`` falls back to settings.RETRIEVAL_MODE
    ("hybrid" by default for RAG answers). `min_score` only gates the vector
    signal; keyword hits need a minimum share of the query's words instead.
    """
    top_k = top_k if top_k is not None else settings.RETRIEVAL_TOP_K
    min_score = min_score if min_score is not None else settings.RETRIEVAL_MIN_SCORE
    mode = mode or settings.RETRIEVAL_MODE

    if mode == KEYWORD_MODE:
        return keyword_search(user, query, top_k=top_k, document_ids=document_ids)
    if mode == HYBRID_MODE:
        return hybrid_retrieve(
            user, query, top_k=top_k, document_ids=document_ids, min_score=min_score
        )
    if mode != VECTOR_MODE:
        raise ValueError(f"Unknown retrieval mode: {mode!r}")

    hits = _vector_search(user, query, top_k=top_k, document_ids=document_ids)
    return [hit for hit in hits if hit.score >= min_score]


def _nearest(chunks: QuerySet[Chunk], distance, count: int) -> list[Chunk]:
    return list(
        chunks.annotate(distance=distance)
        .order_by("distance")
        .select_related("document")
        .defer("embedding", "search")[:count]
    )


def _vector_search(
    user, query: str, *, top_k: int, document_ids: list[int] | None
) -> list[RetrievedChunk]:
    """Cosine-similarity search over embeddings, best first (no score cutoff).

    All users share the HNSW index, so chunks of others crowd out some of the closest
    ones. Only a search over very many chunks accepts that for the speed.
    """
    query_vector = get_embedding_provider().embed_query(query)
    chunks = Chunk.objects.filter(**_base_filters(user, document_ids))
    distance = CosineDistance("embedding", Vector(query_vector))
    limit = settings.EXACT_SEARCH_CHUNKS

    if chunks[limit : limit + 1].exists():
        with transaction.atomic(), connection.cursor() as cursor:
            _tune_hnsw_for_filtered_queries(cursor)
            rows = _nearest(chunks, distance, top_k * HNSW_OVERSAMPLING)
        # Iterative scans return rows only roughly in order.
        rows.sort(key=lambda chunk: chunk.distance)
    else:
        # The index serves only the bare distance, so this compares every chunk.
        rows = _nearest(chunks, distance + 0.0, top_k)
    return [
        RetrievedChunk(
            chunk_id=chunk.id,
            document_id=chunk.document_id,
            document_title=chunk.document.title,
            chunk_index=chunk.chunk_index,
            content=chunk.content,
            score=1.0 - chunk.distance,
            page=chunk.page,
        )
        for chunk in rows[:top_k]
    ]


def _keyword_terms(query: str) -> list[SearchQuery]:
    words = [] if _EXPLICIT_SYNTAX.search(query) else content_words(query)
    if words:
        return [SearchQuery(word, config=settings.FTS_CONFIG) for word in words[:MAX_QUERY_WORDS]]
    folded = fold_spelling(query)
    return [SearchQuery(folded, search_type="websearch", config=settings.FTS_CONFIG)]


def keyword_search(
    user,
    query: str,
    *,
    top_k: int | None = None,
    document_ids: list[int] | None = None,
) -> list[RetrievedChunk]:
    """Full-text search over the generated search vectors, best rank first.

    A passage needs a share of the query's content words, not all of them.
    Quotes or a leading minus switch to websearch syntax, where every word is
    required. So does a query made only of stop words.
    """
    top_k = top_k if top_k is not None else settings.RETRIEVAL_TOP_K
    terms = _keyword_terms(query)
    any_term = functools.reduce(operator.or_, terms)
    found = sum(Case(When(search=term, then=1), default=0) for term in terms)
    rows = (
        # F() matters: a plain name makes Django parse the stored vector as text again.
        Chunk.objects.annotate(rank=SearchRank(F("search"), any_term), found=found)
        .filter(
            search=any_term,
            found__gte=math.ceil(len(terms) * MIN_WORD_SHARE),
            **_base_filters(user, document_ids),
        )
        .order_by("-rank", "document_id", "chunk_index")
        .select_related("document")[:top_k]
    )
    return [
        RetrievedChunk(
            chunk_id=chunk.id,
            document_id=chunk.document_id,
            document_title=chunk.document.title,
            chunk_index=chunk.chunk_index,
            content=chunk.content,
            score=chunk.rank,
            match=KEYWORD_MODE,
            page=chunk.page,
        )
        for chunk in rows
    ]


def hybrid_retrieve(
    user,
    query: str,
    *,
    top_k: int,
    document_ids: list[int] | None,
    min_score: float,
) -> list[RetrievedChunk]:
    """Fuse the vector and keyword signals with Reciprocal Rank Fusion.

    Each signal contributes its own candidate pool (larger than top_k so the
    fusion has room to work with); a chunk seen by both signals accumulates
    RRF weight from both rankings and surfaces on top.
    """
    pool = max(top_k * settings.HYBRID_CANDIDATE_MULTIPLIER, top_k)
    vector_hits = _vector_search(user, query, top_k=pool, document_ids=document_ids)
    vector_hits = [hit for hit in vector_hits if hit.score >= min_score]
    keyword_hits = keyword_search(user, query, top_k=pool, document_ids=document_ids)
    return _rrf_fuse([vector_hits, keyword_hits], top_k=top_k, k=settings.HYBRID_RRF_K)
