"""Tests for keyword (FTS) and hybrid retrieval, and the search mode API."""

import os

import pytest
from django.urls import reverse
from rest_framework import status

from apps.chat.retrieval import RetrievedChunk, _rrf_fuse, hybrid_retrieve, keyword_search
from apps.documents.models import Chunk
from apps.documents.spelling import fold_spelling, folded
from tests.factories import make_ready_document

pytestmark = pytest.mark.django_db

SEARCH_URL = reverse("chat:search")


def chunk(i, title="Doc", content="content", score=0.9, match="vector"):
    return RetrievedChunk(
        chunk_id=i,
        document_id=100 + i,
        document_title=title,
        chunk_index=0,
        content=content,
        score=score,
        match=match,
    )


class TestKeywordSearch:
    """The FTS signal finds literal terms the vector signal can miss."""

    def test_finds_exact_keyword(self, user):
        make_ready_document(user, "Contract", ["The termination clause is 14.3.2b."])
        hits = keyword_search(user, "14.3.2b")
        assert len(hits) == 1
        assert "14.3.2b" in hits[0].content
        assert hits[0].match == "keyword"

    def test_ranks_multi_term_matches_first(self, user):
        make_ready_document(user, "Doc", ["apple banana cherry", "apple dog elephant"])
        hits = keyword_search(user, "apple banana")
        assert hits[0].content == "apple banana cherry"

    def test_respects_owner_isolation(self, user, django_user_model):
        make_ready_document(user, "Mine", ["confidential keyword"])
        other = django_user_model.objects.create_user(username="o", password="x")
        make_ready_document(other, "Theirs", ["confidential keyword"])
        hits = keyword_search(user, "confidential")
        assert [h.document_title for h in hits] == ["Mine"]

    def test_respects_document_ids_filter(self, user):
        doc1 = make_ready_document(user, "Doc 1", ["orange juice"])
        make_ready_document(user, "Doc 2", ["orange juice"])
        hits = keyword_search(user, "orange", document_ids=[doc1.id])
        assert [h.document_id for h in hits] == [doc1.id]

    def test_ignores_non_ready_documents(self, user):
        document = make_ready_document(user, "Draft", ["quantum flux capacitor"])
        document.status = "processing"
        document.save(update_fields=["status"])
        assert keyword_search(user, "quantum") == []

    def test_no_match_returns_empty(self, user):
        make_ready_document(user, "Doc", ["ordinary text"])
        assert keyword_search(user, "zzzqqq") == []

    def test_top_k_limits_results(self, user, settings):
        settings.RETRIEVAL_TOP_K = 2
        make_ready_document(user, "Doc", [f"shared term {i}" for i in range(5)])
        assert len(keyword_search(user, "shared term")) == 2

    def test_quoted_phrase_excludes_terms(self, user):
        make_ready_document(user, "Doc", ["apple pie recipe", "apple crumble recipe"])
        hits = keyword_search(user, 'apple -"apple pie"')
        assert [h.content for h in hits] == ["apple crumble recipe"]

    @pytest.mark.parametrize("query", ['"east desk" bicycle', "desk -east", '"desk east"'])
    def test_explicit_syntax_still_requires_every_word(self, user, query):
        make_ready_document(user, "Doc", ["The east desk lends headphones."])
        assert keyword_search(user, query) == []

    def test_question_finds_a_passage_without_every_word(self, user):
        make_ready_document(
            user, "Handbook", ["The reading room opens at nine.", "Return the bicycle by noon."]
        )
        hits = keyword_search(user, "Where should I return a rented bicycle?")
        assert [hit.chunk_index for hit in hits] == [1]

    def test_common_words_are_not_evidence(self, user):
        make_ready_document(user, "Handbook", ["What is the use of it?"])
        assert keyword_search(user, "What is the loan period?") == []

    def test_long_question_needs_more_than_one_shared_word(self, user):
        make_ready_document(user, "Doc", ["library cards", "the library repairs a bicycle lock"])
        hits = keyword_search(user, "Can the library replace my broken bicycle lock today?")
        assert [hit.chunk_index for hit in hits] == [1]

    def test_query_of_only_common_words_must_match_in_full(self, user):
        make_ready_document(user, "Play", ["whether to do it", "to be or not to be"])
        assert [hit.chunk_index for hit in keyword_search(user, "to be")] == [1]

    def test_rank_uses_the_stored_vector(self, user):
        # Parsed again as English, "policies" becomes a stem that the query never matches.
        make_ready_document(user, "Doc", ["policies", "policies about policies"])
        hits = keyword_search(user, "policies")
        assert [hit.chunk_index for hit in hits] == [1, 0]
        assert hits[0].score > hits[1].score > 0

    def test_pasted_page_is_a_valid_query(self, user):
        make_ready_document(user, "Doc", ["word1 word2 word3"])
        assert keyword_search(user, " ".join(f"word{n}" for n in range(300))) == []


class TestPersianSpelling:
    """The index and the query agree on variants a reader does not notice."""

    @pytest.mark.parametrize("query", ["کتاب", "كتاب", "کتاب\u200cها", "24 روز", "۲۴ روز"])
    def test_variants_find_the_same_passage(self, user, query):
        make_ready_document(user, "راهنما", ["کتاب\u200cهای امانی را تا ۲۴ روز نگه دارید."])
        assert [hit.chunk_index for hit in keyword_search(user, query)] == [0]

    def test_quoted_phrase_ignores_the_joiner(self, user):
        make_ready_document(user, "راهنما", ["پایگاه\u200cدادهٔ جدید", "پایگاه خبری و داده"])
        hits = keyword_search(user, '"پایگاه داده"')
        assert [hit.chunk_index for hit in hits] == [0]

    def test_database_folds_exactly_like_python(self, user):
        arabic_block = "".join(map(chr, range(0x0600, 0x0700)))
        content = f"{arabic_block} a\u200cb Latin 123"
        make_ready_document(user, "Doc", [content])
        assert Chunk.objects.values_list(folded("content"), flat=True).get() == fold_spelling(
            content
        )


class TestReciprocalRankFusion:
    """Pure fusion logic: deterministic, both-signals boost, top_k respected."""

    def test_both_signals_float_to_the_top(self):
        fused = _rrf_fuse(
            [
                [chunk(1), chunk(2), chunk(3)],
                [chunk(2, match="keyword"), chunk(4, match="keyword")],
            ],
            top_k=5,
            k=60,
        )
        assert fused[0].chunk_id == 2  # seen by both rankings
        assert fused[0].match == "both"
        assert fused[1].chunk_id == 1  # rank 1 of the first ranking

    def test_fusion_is_deterministic_on_ties(self):
        left = _rrf_fuse([[chunk(7), chunk(9)], []], top_k=5, k=60)
        right = _rrf_fuse([[chunk(7), chunk(9)], []], top_k=5, k=60)
        assert [c.chunk_id for c in left] == [c.chunk_id for c in right]

    def test_top_k_truncates(self):
        ranking = [chunk(i) for i in range(10)]
        assert len(_rrf_fuse([ranking, []], top_k=3, k=60)) == 3

    def test_fused_score_is_sum_of_reciprocal_ranks(self):
        fused = _rrf_fuse([[chunk(1), chunk(2)], [chunk(1, match="keyword")]], top_k=5, k=60)
        expected = round(1 / 61 + 1 / 61, 6)  # rank 1 in both rankings; API scores are rounded
        assert fused[0].chunk_id == 1
        assert fused[0].score == pytest.approx(expected, abs=1e-9)

    def test_single_signal_result_keeps_its_origin(self):
        fused = _rrf_fuse(
            [[chunk(1)], [chunk(2, match="keyword"), chunk(3, match="keyword")]], top_k=3, k=60
        )
        assert fused[0].match == "vector"
        assert fused[1].match == "keyword"


class TestHybridRetrieve:
    """The hybrid path combines pools and honours min_score for vector hits."""

    def test_keyword_hit_survives_low_vector_score(self, user, settings):
        settings.RETRIEVAL_MIN_SCORE = 0.99  # vector signal filtered out entirely
        make_ready_document(user, "Doc", ["the qwertyxiom protocol"])
        hits = hybrid_retrieve(user, "qwertyxiom", top_k=5, document_ids=None, min_score=0.99)
        assert len(hits) == 1
        assert hits[0].match == "keyword"

    def test_owner_isolation(self, user, django_user_model):
        make_ready_document(user, "Mine", ["hybrid pie recipe"])
        other = django_user_model.objects.create_user(username="o2", password="x")
        make_ready_document(other, "Theirs", ["hybrid pie recipe"])
        hits = hybrid_retrieve(user, "pie recipe", top_k=5, document_ids=None, min_score=0.0)
        assert [h.document_title for h in hits] == ["Mine"]

    def test_no_hits_at_all(self, user):
        assert (
            hybrid_retrieve(user, "nothing matches this", top_k=5, document_ids=None, min_score=0.9)
            == []
        )


class TestSearchModeApi:
    @pytest.mark.parametrize("options", [{}, {"mode": None}])
    def test_missing_or_null_mode_uses_the_search_default(self, auth_api, user, settings, options):
        settings.RETRIEVAL_MODE = "keyword"
        make_ready_document(user, "Policy", ["LUMA4827"])
        response = auth_api.post(SEARCH_URL, {"query": "LUMA4827", **options}, format="json")

        assert response.status_code == status.HTTP_200_OK
        configured = os.environ.get("SEARCH_MODE", "hybrid")
        assert response.data[0]["match"] == ("both" if configured == "hybrid" else configured)

    def test_explicit_vector_skips_keyword_only_hits(self, auth_api, user, settings):
        settings.SEARCH_MODE = "hybrid"
        settings.RETRIEVAL_MIN_SCORE = 0.99
        make_ready_document(user, "Policy", ["Rule LUMA4827 covers bicycle loans"])
        query = {"query": "LUMA4827"}

        default = auth_api.post(SEARCH_URL, query)
        vector = auth_api.post(SEARCH_URL, {**query, "mode": "vector"})

        assert default.status_code == vector.status_code == status.HTTP_200_OK
        assert default.data[0]["match"] == "keyword"
        assert vector.data == []

    def test_keyword_mode_finds_exact_term(self, auth_api, user):
        make_ready_document(user, "Doc", ["clause 14.3.2b governs termination"])
        response = auth_api.post(SEARCH_URL, {"query": "14.3.2b", "mode": "keyword"})
        assert response.status_code == status.HTTP_200_OK
        assert len(response.data) == 1
        assert response.data[0]["match"] == "keyword"

    def test_invalid_mode_rejected(self, auth_api):
        response = auth_api.post(SEARCH_URL, {"query": "x", "mode": "magic"})
        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_default_mode_is_settings_controlled(self, auth_api, user, settings):
        settings.SEARCH_MODE = "keyword"
        make_ready_document(user, "Doc", ["clause 14.3.2b governs termination"])
        response = auth_api.post(SEARCH_URL, {"query": "14.3.2b"})
        assert response.status_code == status.HTTP_200_OK
        assert len(response.data) == 1
        assert response.data[0]["match"] == "keyword"

    def test_vector_mode_still_reports_match_vector(self, auth_api, user):
        make_ready_document(user, "Doc", ["nearest neighbour text"])
        response = auth_api.post(SEARCH_URL, {"query": "neighbour", "mode": "vector"})
        assert response.status_code == status.HTTP_200_OK
        assert response.data[0]["match"] == "vector"

    def test_hybrid_mode_returns_results(self, auth_api, user):
        make_ready_document(user, "Doc", ["pineapple segmentation fault"])
        response = auth_api.post(SEARCH_URL, {"query": "pineapple", "mode": "hybrid"})
        assert response.status_code == status.HTTP_200_OK
        assert len(response.data) >= 1


class TestUnknownModeValue:
    """retrieve() rejects bogus modes loudly (programmer error, not a 500)."""

    def test_retrieve_raises_on_unknown_mode(self, user):
        from apps.chat import retrieval

        with pytest.raises(ValueError, match="Unknown retrieval mode"):
            retrieval.retrieve(user, "query", mode="fuzzy")
