from unittest.mock import Mock

import pytest

from apps.chat.rewrite import rewrite_question
from apps.common.ai.llm import LLMProvider, LLMResult, LLMTransientError

HISTORY = [
    {"role": "user", "content": "How do I return a bike?"},
    {"role": "assistant", "content": "At the front desk [1]."},
]


@pytest.fixture
def rewriter(monkeypatch, settings):
    settings.LLM_PROVIDER = "openai"
    provider = Mock(spec=LLMProvider)
    monkeypatch.setattr("apps.chat.rewrite.get_llm_provider", lambda: provider)
    return provider.generate


def response(text):
    return LLMResult(text=text, prompt_tokens=None, completion_tokens=None, model="test")


def test_the_model_reads_the_conversation_as_one_text(rewriter):
    rewriter.return_value = response("  When is the bike due?  ")
    assert rewrite_question(HISTORY, "When?") == "When is the bike due?"
    [message] = rewriter.call_args.kwargs["messages"]
    assert message["role"] == "user"
    conversation = "User: How do I return a bike?\nAssistant: At the front desk [1]."
    assert f"{conversation}\n\nLast question: When?\n" in message["content"]


def test_rewriting_can_be_disabled(rewriter, settings):
    settings.QUERY_REWRITE_ENABLED = False
    assert rewrite_question(HISTORY, "When?") is None
    rewriter.assert_not_called()


@pytest.mark.parametrize("value", ["   ", "x" * 11, LLMTransientError("offline")])
def test_useless_rewrites_are_dropped(rewriter, settings, value):
    settings.REWRITE_MAX_CHARS = 10
    if isinstance(value, Exception):
        rewriter.side_effect = value
    else:
        rewriter.return_value = response(value)
    assert rewrite_question(HISTORY, "When?") is None
    rewriter.assert_called_once()


def test_the_offline_provider_is_not_asked(monkeypatch):
    factory = Mock(side_effect=AssertionError("The offline model cannot rewrite questions"))
    monkeypatch.setattr("apps.chat.rewrite.get_llm_provider", factory)
    assert rewrite_question(HISTORY, "When?") is None
