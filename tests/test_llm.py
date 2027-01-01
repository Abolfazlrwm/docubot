"""Tests for LLM provider abstraction."""

import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from urllib.parse import urlparse

import httpx
import pytest
from django.conf import settings

from apps.common.ai import llm
from apps.common.ai.llm import (
    AnthropicLLMProvider,
    FakeLLMProvider,
    LLMPermanentError,
    LLMResult,
    LLMTransientError,
    OpenAICompatibleLLMProvider,
    get_llm_provider,
)


def test_fake_provider_echoes_context():
    provider = FakeLLMProvider()
    result = provider.generate(
        system="You are helpful.",
        messages=[
            {
                "role": "user",
                "content": (
                    "=== CONTEXT START ===\n[1] (Doc) Hello world\n=== CONTEXT END ===\n\n"
                    "Question: What does it say?"
                ),
            }
        ],
    )
    assert isinstance(result, LLMResult)
    assert "Based on the provided context [1]:" in result.text
    assert "Hello world" in result.text
    assert result.model == "fake-llm"
    assert result.prompt_tokens > 0
    assert result.completion_tokens > 0


def test_fake_provider_no_context_echoes_question():
    provider = FakeLLMProvider()
    result = provider.generate(
        system="You are helpful.",
        messages=[{"role": "user", "content": "What is the meaning of life?"}],
    )
    assert "Echo: What is the meaning of life?" in result.text


def test_fake_provider_records_calls():
    provider = FakeLLMProvider()
    provider.generate("sys", [{"role": "user", "content": "hello"}])
    provider.generate("sys2", [{"role": "user", "content": "world"}])
    assert len(provider.calls) == 2
    assert provider.calls[0]["system"] == "sys"
    assert provider.calls[0]["messages"][0]["content"] == "hello"


def test_fake_provider_custom_model():
    provider = FakeLLMProvider(model="custom-fake")
    result = provider.generate("sys", [{"role": "user", "content": "test"}])
    assert result.model == "custom-fake"


def test_openai_provider_success():
    def handler(request):
        # Return a valid chat completion response
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "Answer from OpenAI"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                "model": "gpt-4o-mini",
            },
        )

    provider = OpenAICompatibleLLMProvider(
        base_url="https://api.openai.com/v1",
        api_key="test-key",
        model="gpt-4o-mini",
        timeout=5,
        max_tokens=100,
        transport=httpx.MockTransport(handler),
    )
    result = provider.generate("system", [{"role": "user", "content": "hello"}])
    assert result.text == "Answer from OpenAI"
    assert result.prompt_tokens == 10
    assert result.completion_tokens == 5
    assert result.model == "gpt-4o-mini"


def test_openai_provider_malformed_body_is_permanent():
    """A 200 that lacks the expected fields must not surface as a KeyError/500."""
    provider = OpenAICompatibleLLMProvider(
        base_url="https://api.openai.com/v1",
        api_key="test-key",
        model="gpt-4o-mini",
        timeout=5,
        max_tokens=100,
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"choices": []})),
    )
    with pytest.raises(LLMPermanentError, match="unexpected response shape"):
        provider.generate("sys", [{"role": "user", "content": "hello"}])


def test_openai_provider_non_json_body_is_permanent():
    provider = OpenAICompatibleLLMProvider(
        base_url="https://api.openai.com/v1",
        api_key="test-key",
        model="gpt-4o-mini",
        timeout=5,
        max_tokens=100,
        transport=httpx.MockTransport(lambda request: httpx.Response(200, text="<html>502</html>")),
    )
    with pytest.raises(LLMPermanentError, match="non-JSON"):
        provider.generate("sys", [{"role": "user", "content": "hello"}])


def test_anthropic_provider_malformed_body_is_permanent():
    provider = AnthropicLLMProvider(
        base_url="https://api.anthropic.com",
        api_key="test-key",
        model="claude-3-5-haiku-latest",
        timeout=5,
        max_tokens=100,
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"id": "msg_1"})),
    )
    with pytest.raises(LLMPermanentError, match="unexpected response shape"):
        provider.generate("sys", [{"role": "user", "content": "hello"}])


@pytest.mark.parametrize(
    "choice",
    [
        {"message": {"content": None}},
        {"message": {"content": "\n"}},
        {"message": {"content": "Paris is"}, "finish_reason": "length"},
        {"message": {"content": "Paris is"}, "finish_reason": "content_filter"},
    ],
)
def test_openai_reply_without_a_complete_answer_is_transient(choice):
    provider = OpenAICompatibleLLMProvider(
        base_url="https://api.openai.com/v1",
        api_key="test-key",
        model="gpt-4o-mini",
        timeout=5,
        max_tokens=100,
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"choices": [choice]})
        ),
    )
    with pytest.raises(LLMTransientError, match="answer"):
        provider.generate("sys", [{"role": "user", "content": "hello"}])


@pytest.mark.parametrize(
    "reply",
    [
        {"content": [], "stop_reason": "end_turn"},
        {"content": [{"type": "text", "text": "Paris is"}], "stop_reason": "max_tokens"},
    ],
)
def test_anthropic_reply_without_a_complete_answer_is_transient(reply):
    provider = AnthropicLLMProvider(
        base_url="https://api.anthropic.com",
        api_key="test-key",
        model="claude-3-haiku",
        timeout=5,
        max_tokens=100,
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=reply)),
    )
    with pytest.raises(LLMTransientError, match="answer"):
        provider.generate("sys", [{"role": "user", "content": "hello"}])


def test_openai_provider_rate_limit_is_transient():
    provider = OpenAICompatibleLLMProvider(
        base_url="https://api.openai.com/v1",
        api_key="test-key",
        model="gpt-4o-mini",
        timeout=5,
        max_tokens=100,
        transport=httpx.MockTransport(lambda request: httpx.Response(429, json={})),
    )
    with pytest.raises(LLMTransientError, match="429"):
        provider.generate("sys", [{"role": "user", "content": "hello"}])


def test_openai_provider_server_error_is_transient():
    provider = OpenAICompatibleLLMProvider(
        base_url="https://api.openai.com/v1",
        api_key="test-key",
        model="gpt-4o-mini",
        timeout=5,
        max_tokens=100,
        transport=httpx.MockTransport(lambda request: httpx.Response(503, json={})),
    )
    with pytest.raises(LLMTransientError, match="503"):
        provider.generate("sys", [{"role": "user", "content": "hello"}])


def test_openai_provider_bad_request_is_permanent():
    provider = OpenAICompatibleLLMProvider(
        base_url="https://api.openai.com/v1",
        api_key="test-key",
        model="gpt-4o-mini",
        timeout=5,
        max_tokens=100,
        transport=httpx.MockTransport(lambda request: httpx.Response(400, json={})),
    )
    with pytest.raises(LLMPermanentError, match="400"):
        provider.generate("sys", [{"role": "user", "content": "hello"}])


def test_openai_provider_network_error_is_transient():
    def handler(request):
        raise httpx.ConnectError("no network")

    provider = OpenAICompatibleLLMProvider(
        base_url="https://api.openai.com/v1",
        api_key="test-key",
        model="gpt-4o-mini",
        timeout=5,
        max_tokens=100,
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(LLMTransientError, match="request failed"):
        provider.generate("sys", [{"role": "user", "content": "hello"}])


def test_openai_provider_timeout_is_transient():
    def handler(request):
        raise httpx.TimeoutException("timeout")

    provider = OpenAICompatibleLLMProvider(
        base_url="https://api.openai.com/v1",
        api_key="test-key",
        model="gpt-4o-mini",
        timeout=5,
        max_tokens=100,
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(LLMTransientError, match="timed out"):
        provider.generate("sys", [{"role": "user", "content": "hello"}])


def test_anthropic_provider_success():
    def handler(request):
        return httpx.Response(
            200,
            json={
                "content": [{"type": "text", "text": "Answer from Anthropic"}],
                "usage": {"input_tokens": 15, "output_tokens": 8},
                "model": "claude-3-haiku",
            },
        )

    provider = AnthropicLLMProvider(
        base_url="https://api.anthropic.com",
        api_key="test-key",
        model="claude-3-haiku",
        timeout=5,
        max_tokens=100,
        transport=httpx.MockTransport(handler),
    )
    result = provider.generate("system", [{"role": "user", "content": "hello"}])
    assert result.text == "Answer from Anthropic"
    assert result.prompt_tokens == 15
    assert result.completion_tokens == 8
    assert result.model == "claude-3-haiku"


def test_anthropic_provider_rate_limit_is_transient():
    provider = AnthropicLLMProvider(
        base_url="https://api.anthropic.com",
        api_key="test-key",
        model="claude-3-haiku",
        timeout=5,
        max_tokens=100,
        transport=httpx.MockTransport(lambda request: httpx.Response(429, json={})),
    )
    with pytest.raises(LLMTransientError, match="429"):
        provider.generate("sys", [{"role": "user", "content": "hello"}])


def test_anthropic_provider_bad_request_is_permanent():
    provider = AnthropicLLMProvider(
        base_url="https://api.anthropic.com",
        api_key="test-key",
        model="claude-3-haiku",
        timeout=5,
        max_tokens=100,
        transport=httpx.MockTransport(lambda request: httpx.Response(400, json={})),
    )
    with pytest.raises(LLMPermanentError, match="400"):
        provider.generate("sys", [{"role": "user", "content": "hello"}])


def test_anthropic_provider_network_error_is_transient():
    def handler(request):
        raise httpx.ConnectError("no network")

    provider = AnthropicLLMProvider(
        base_url="https://api.anthropic.com",
        api_key="test-key",
        model="claude-3-haiku",
        timeout=5,
        max_tokens=100,
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(LLMTransientError, match="request failed"):
        provider.generate("sys", [{"role": "user", "content": "hello"}])


def test_factory_returns_fake(settings):
    settings.LLM_PROVIDER = "fake"
    provider = get_llm_provider()
    assert isinstance(provider, FakeLLMProvider)


def test_factory_returns_openai(settings):
    settings.LLM_PROVIDER = "openai"
    settings.LLM_API_KEY = "test-key"
    settings.LLM_MODEL = "gpt-4o-mini"
    provider = get_llm_provider()
    assert isinstance(provider, OpenAICompatibleLLMProvider)


def test_factory_returns_anthropic(settings):
    settings.LLM_PROVIDER = "anthropic"
    settings.LLM_API_KEY = "test-key"
    settings.LLM_MODEL = "claude-3-haiku"
    provider = get_llm_provider()
    assert isinstance(provider, AnthropicLLMProvider)


def test_factory_rejects_unknown_provider(settings):
    settings.LLM_PROVIDER = "nonsense"
    with pytest.raises(LLMPermanentError, match="nonsense"):
        get_llm_provider()


def test_openai_provider_empty_base_url_defaults():
    """The factory function handles empty base_url, not the constructor directly."""
    # This test verifies the factory behavior, not the constructor
    from apps.common.ai.llm import get_llm_provider

    settings.LLM_PROVIDER = "openai"
    settings.LLM_API_KEY = "test-key"
    settings.LLM_MODEL = "gpt-4o-mini"
    settings.LLM_BASE_URL = ""

    provider = get_llm_provider()
    assert "api.openai.com/v1" in str(provider._client.base_url)


def test_anthropic_provider_empty_base_url_defaults():
    """The factory function handles empty base_url, not the constructor directly."""
    from apps.common.ai.llm import get_llm_provider

    settings.LLM_PROVIDER = "anthropic"
    settings.LLM_API_KEY = "test-key"
    settings.LLM_MODEL = "claude-3-haiku"
    settings.LLM_BASE_URL = ""

    provider = get_llm_provider()
    assert urlparse(str(provider._client.base_url)).hostname == "api.anthropic.com"


def test_llm_result_dataclass():
    result = LLMResult(
        text="answer",
        prompt_tokens=10,
        completion_tokens=5,
        model="test-model",
    )
    assert result.text == "answer"
    assert result.prompt_tokens == 10
    assert result.completion_tokens == 5
    assert result.model == "test-model"


def test_parallel_first_requests_share_one_http_client(monkeypatch):
    monkeypatch.setattr(llm, "_HTTP_CLIENTS", {})
    build = OpenAICompatibleLLMProvider._build_client

    def slow_build(self, *args):
        time.sleep(0.05)
        return build(self, *args)

    monkeypatch.setattr(OpenAICompatibleLLMProvider, "_build_client", slow_build)
    together = Barrier(4, timeout=5)

    def connect(_):
        together.wait()
        return OpenAICompatibleLLMProvider(
            base_url="https://llm.example.com/v1", api_key="key", model="m", timeout=5, max_tokens=9
        )._client

    with ThreadPoolExecutor(4) as pool:
        clients = list(pool.map(connect, range(4)))
    assert all(client is clients[0] for client in clients)
