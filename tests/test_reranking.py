import json
from unittest.mock import Mock, patch

import pytest
from django.urls import reverse

from apps.chat import reranking, services
from apps.chat.models import Conversation, Message
from apps.chat.ranking import RetrievedChunk
from apps.chat.serializers import MessageSerializer
from tests.factories import make_ready_document


@pytest.fixture
def hits():
    return [
        RetrievedChunk(1, 10, "Handbook", 0, "Check-in closes at noon.", 0.032, page=4),
        RetrievedChunk(2, 20, "Bikes", 1, "Return bikes at the east desk.", 0.016, page=7),
    ]


@pytest.fixture
def encoder(monkeypatch):
    model = Mock()
    model.rerank.return_value = [-1.0, 1.0]
    monkeypatch.setattr(reranking, "_load_encoder", Mock(return_value=model))
    return model


def test_requests_only_load_weights_from_the_cache(hits, settings):
    settings.RERANKER_CACHE_DIR = "/models"
    with patch("fastembed.rerank.cross_encoder.TextCrossEncoder") as factory:
        factory.return_value.rerank.return_value = [1.0, 1.0]
        reranking._load_encoder.cache_clear()
        try:
            for query in ("Where?", "When?"):
                assert reranking.rerank(query, hits) == hits
            factory.assert_called_once_with(
                model_name=reranking.RERANKER,
                cache_dir="/models",
                threads=2,
                local_files_only=True,
            )
        finally:
            reranking._load_encoder.cache_clear()


def test_zero_or_one_candidate_does_not_load_a_model(hits, encoder):
    for group in ([], hits[:1]):
        assert reranking.rerank("Why?", group) == group
    reranking._load_encoder.assert_not_called()


@pytest.mark.parametrize("scores", [[1], [1, 2, 3], [1, float("nan")], [float("inf"), 1]])
def test_partial_and_non_finite_scores_fail_evaluation(hits, encoder, scores):
    encoder.rerank.return_value = scores
    with pytest.raises(reranking.RerankingError):
        reranking.rerank("When?", hits)


@pytest.mark.parametrize("streaming", [False, True])
def test_prompt_saved_sources_and_citations_follow_the_reranked_order(
    user, hits, encoder, streaming, settings, monkeypatch
):
    settings.CHAT_RERANK_ENABLED = True
    settings.RETRIEVAL_MODE = "hybrid"
    conversation = Conversation.objects.create(owner=user)
    query = "Where should I return the bike?"
    retrieve = Mock(return_value=hits)
    monkeypatch.setattr(services, "retrieve", retrieve)
    if streaming:
        events = list(services.stream_answer(user, conversation, query, document_ids=[10, 20]))
        assert events[0].startswith("event: sources")
        assert events[-1].startswith("event: done")
        initial = json.loads(events[0].split("data: ", 1)[1])
        payload = json.loads(events[-1].split("data: ", 1)[1])
        assert initial["sources"] == payload["sources"]
    else:
        reply = services.ask_question(user, conversation, query, document_ids=[10, 20])
        payload = MessageSerializer(reply).data

    retrieve.assert_called_once_with(
        user,
        query,
        top_k=settings.CHAT_RERANK_CANDIDATES,
        document_ids=[10, 20],
        mode="hybrid",
    )
    encoder.rerank.assert_called_once_with(query, [item.content for item in hits], batch_size=4)
    reply = conversation.messages.get(role=Message.Role.ASSISTANT)
    assert "east desk" in reply.content
    assert reply.sources == payload["sources"]
    assert [s["document_id"] for s in reply.sources] == [20, 10]
    assert [s["score"] for s in reply.sources] == [hits[1].score, hits[0].score]
    citation = payload["citations"][0]
    assert (citation["number"], citation["document_id"], citation["page"]) == (1, 20, 7)


def test_a_follow_up_is_reranked_by_its_rewritten_question(
    user, hits, encoder, settings, monkeypatch
):
    settings.CHAT_RERANK_ENABLED = True
    conversation = Conversation.objects.create(owner=user)
    conversation.messages.create(role=Message.Role.USER, content="Can I borrow a bike?")
    query = "Where should I return the bike?"
    monkeypatch.setattr(services, "rewrite_question", lambda *_: query)
    monkeypatch.setattr(services, "retrieve", Mock(return_value=hits))
    reply = services.ask_question(user, conversation, "Where should I return it?", mode="hybrid")
    encoder.rerank.assert_called_once_with(query, [item.content for item in hits], batch_size=4)
    assert [source["document_id"] for source in reply.sources] == [20, 10]


@pytest.mark.parametrize(("candidates", "page"), [(2, 7), (0, 4)])
def test_chat_keeps_the_best_of_a_larger_candidate_pool(
    user, hits, encoder, settings, monkeypatch, candidates, page
):
    settings.CHAT_RERANK_ENABLED = True
    settings.CHAT_RERANK_CANDIDATES = candidates
    settings.RETRIEVAL_TOP_K = 1
    monkeypatch.setattr(services, "retrieve", lambda *_, top_k, **__: hits[:top_k])
    conversation = Conversation.objects.create(owner=user)
    reply = services.ask_question(user, conversation, "Where?", mode="hybrid")
    assert [source["page"] for source in reply.sources] == [page]


@pytest.mark.parametrize(
    ("enabled", "mode"), [(False, "hybrid"), (True, "keyword"), (True, "vector")]
)
def test_disabled_or_single_signal_chat_keeps_retrieval_order(
    user, hits, encoder, settings, monkeypatch, enabled, mode
):
    settings.CHAT_RERANK_ENABLED = enabled
    monkeypatch.setattr(services, "retrieve", Mock(return_value=hits))
    conversation = Conversation.objects.create(owner=user)
    reply = services.ask_question(user, conversation, "Where?", mode=mode)
    assert reply.sources[0]["document_id"] == 10
    reranking._load_encoder.assert_not_called()


def test_search_does_not_rerank_even_when_chat_does(auth_api, user, settings, encoder):
    settings.CHAT_RERANK_ENABLED = True
    make_ready_document(user, "Rules", ["Lending desk", "Return desk"])
    response = auth_api.post(reverse("chat:search"), {"query": "desk", "mode": "hybrid"})
    assert response.status_code == 200
    assert len(response.data) == 2
    reranking._load_encoder.assert_not_called()


@pytest.mark.parametrize("failure", ["loading", "inference", "incomplete"])
def test_optional_encoder_failure_preserves_the_original_sources(
    user, hits, encoder, settings, monkeypatch, caplog, failure
):
    settings.CHAT_RERANK_ENABLED = True
    monkeypatch.setattr(services, "retrieve", Mock(return_value=hits))
    if failure == "loading":
        reranking._load_encoder.side_effect = OSError("unavailable weights")
    elif failure == "inference":
        encoder.rerank.side_effect = RuntimeError("private model input")
    else:
        encoder.rerank.return_value = [1.0]
    conversation = Conversation.objects.create(owner=user)
    reply = services.ask_question(user, conversation, "When?", mode="hybrid")
    assert [source["page"] for source in reply.sources] == [4, 7]
    assert "keeping hybrid order" in caplog.text
    assert "private model input" not in caplog.text
