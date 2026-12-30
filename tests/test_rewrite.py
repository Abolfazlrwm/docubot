from unittest.mock import Mock

import pytest

from apps.chat.models import Conversation, Message
from apps.chat.rewrite import REWRITE_SYSTEM_PROMPT, rewrite_question
from apps.chat.services import ask_question, stream_answer
from apps.common.ai.llm import LLMProvider, LLMResult, LLMTransientError
from tests.factories import make_ready_document

pytestmark = pytest.mark.django_db


@pytest.fixture
def conversation(user):
    return Conversation.objects.create(owner=user)


@pytest.fixture
def rewriter(monkeypatch, settings):
    settings.LLM_PROVIDER = "openai"
    provider = Mock(spec=LLMProvider)
    monkeypatch.setattr("apps.chat.rewrite.get_llm_provider", lambda: provider)
    return provider.generate


def response(text):
    return LLMResult(text=text, prompt_tokens=None, completion_tokens=None, model="test")


def test_first_turn_skips_rewriting(conversation, rewriter):
    assert rewrite_question(conversation, "Refunds?") == "Refunds?"
    rewriter.assert_not_called()


def test_rewriting_can_be_disabled(conversation, rewriter, settings):
    settings.QUERY_REWRITE_ENABLED = False
    conversation.messages.create(role="user", content="Refunds?")
    assert rewrite_question(conversation, "And for cars?") == "And for cars?"
    rewriter.assert_not_called()


def test_rewriter_receives_recent_messages_in_order(conversation, rewriter, settings):
    settings.QUERY_REWRITE_MAX_HISTORY = 2
    conversation.messages.create(role="user", content="Older question")
    conversation.messages.create(role="user", content="How do I return a bike?")
    conversation.messages.create(role="assistant", content="At the front desk.")
    rewriter.return_value = response("  bicycle return deadline  ")
    assert rewrite_question(conversation, "When?") == "bicycle return deadline"
    rewriter.assert_called_once_with(
        system=REWRITE_SYSTEM_PROMPT,
        messages=[
            {"role": "user", "content": "How do I return a bike?"},
            {"role": "assistant", "content": "At the front desk."},
            {"role": "user", "content": "Question to rewrite: When?"},
        ],
    )


@pytest.mark.parametrize("value", ["   ", "x" * 11, LLMTransientError("offline")])
def test_failed_rewrites_fall_back_to_the_whole_question(conversation, rewriter, settings, value):
    settings.REWRITE_MAX_CHARS = 10
    conversation.messages.create(role="user", content="Previous question")
    if isinstance(value, Exception):
        rewriter.side_effect = value
    else:
        rewriter.return_value = response(value)
    assert rewrite_question(conversation, "What about bicycles?") == "What about bicycles?"
    rewriter.assert_called_once()


@pytest.mark.parametrize("query", ["زمان بازگشت دوچرخه", "bicycle return deadline"])
def test_fake_provider_skips_rewrite_without_loading_history(
    conversation, query, django_assert_num_queries, monkeypatch
):
    conversation.messages.create(role="user", content="Previous question")
    factory = Mock(side_effect=AssertionError("The offline model cannot rewrite questions"))
    monkeypatch.setattr("apps.chat.rewrite.get_llm_provider", factory)
    with django_assert_num_queries(0):
        assert rewrite_question(conversation, query) == query


@pytest.mark.parametrize("streaming", [False, True])
def test_fake_followup_still_matches_exact_keywords(user, conversation, streaming):
    conversation.messages.create(role="user", content="When can I borrow a bicycle?")
    doc = make_ready_document(user, "Handbook", ["The return deadline is noon."])
    if streaming:
        list(stream_answer(user, conversation, "deadline", mode="keyword"))
    else:
        ask_question(user, conversation, "deadline", mode="keyword")
    answer = conversation.messages.get(role=Message.Role.ASSISTANT)
    assert [item["document_id"] for item in answer.sources] == [doc.pk]


@pytest.mark.parametrize("streaming", [False, True])
def test_only_retrieval_uses_the_rewrite(user, conversation, streaming, monkeypatch):
    conversation.messages.create(role="user", content="How does the engine work?")
    monkeypatch.setattr("apps.chat.services.rewrite_question", lambda *args: "turbine")
    doc = make_ready_document(user, "Manual", ["The turbine uses fuel."])
    if streaming:
        list(stream_answer(user, conversation, "How much?", mode="keyword"))
    else:
        ask_question(user, conversation, "How much?", mode="keyword")
    question, answer = conversation.messages.order_by("pk")[1:]
    assert question.content == "How much?"
    assert [item["document_id"] for item in answer.sources] == [doc.pk]
