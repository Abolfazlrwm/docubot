"""Tests for the SSE streaming answer endpoint and stream-capable providers."""

import json

import httpx
import pytest
from django.urls import reverse
from rest_framework import status

from apps.chat.models import Conversation, Message
from apps.chat.services import NO_CONTEXT_ANSWER, stream_answer
from apps.common.ai.llm import (
    AnthropicLLMProvider,
    FakeLLMProvider,
    LLMPermanentError,
    LLMProvider,
    LLMResult,
    LLMTransientError,
    OpenAICompatibleLLMProvider,
)
from tests.factories import make_ready_document

pytestmark = pytest.mark.django_db


def stream_url(conversation_pk: int) -> str:
    return reverse("chat:conversation-messages-stream", args=[conversation_pk])


def read_sse(response) -> list[tuple[str, dict]]:
    """Consume a StreamingHttpResponse and return parsed (event, payload) pairs."""
    assert response.streaming
    body = b"".join(chunk for chunk in response.streaming_content).decode("utf-8")
    events = []
    for block in body.split("\n\n"):
        if not block.strip():
            continue
        event_name = ""
        payload = {}
        for line in block.splitlines():
            if line.startswith("event: "):
                event_name = line[len("event: ") :]
            elif line.startswith("data: "):
                payload = json.loads(line[len("data: ") :])
        events.append((event_name, payload))
    return events


def patch_provider(monkeypatch, provider):
    from apps.chat import services as chat_services

    monkeypatch.setattr(chat_services, "get_llm_provider", lambda: provider)
    return provider


class TestStreamEndpoint:
    """POST /conversations/{id}/messages/stream/"""

    def test_requires_authentication(self, api, user):
        conversation = Conversation.objects.create(owner=user)
        response = api.post(stream_url(conversation.pk), {"content": "Paris?"})
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_other_users_conversation_returns_404(self, auth_api, user):
        from django.contrib.auth import get_user_model

        other = get_user_model().objects.create_user(
            username="other", email="other@example.com", password="pass"
        )
        conversation = Conversation.objects.create(owner=other)
        response = auth_api.post(stream_url(conversation.pk), {"content": "Paris?"})
        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_streams_sources_then_deltas_then_done(self, auth_api, user, monkeypatch):
        make_ready_document(user, "Doc", ["The capital of France is Paris."])
        conversation = Conversation.objects.create(owner=user)
        provider = patch_provider(monkeypatch, FakeLLMProvider())

        response = auth_api.post(
            stream_url(conversation.pk), {"content": "What is the capital of France?"}
        )

        assert response.status_code == status.HTTP_200_OK
        assert response["Content-Type"] == "text/event-stream"
        assert response["Cache-Control"] == "no-cache"

        events = read_sse(response)
        names = [name for name, _ in events]
        assert names[0] == "sources"
        assert names[-1] == "done"
        assert names[1:-1] == ["delta"] * len(names[1:-1]) and len(names) > 2

        # sources event: numbered snapshot matching the retrieval result
        sources = events[0][1]["sources"]
        assert sources[0]["document_title"] == "Doc"
        assert "Paris" in sources[0]["snippet"]

        # deltas concatenate to the persisted assistant content
        streamed_text = "".join(payload["text"] for name, payload in events if name == "delta")
        assert streamed_text
        done = events[-1][1]
        assert done["content"] == streamed_text
        assert done["message_id"] > 0
        assert done["model"] == "fake-llm"
        assert done["prompt_tokens"] > 0

        # the turn was persisted exactly like the JSON endpoint
        assert conversation.messages.count() == 2
        assistant = conversation.messages.filter(role=Message.Role.ASSISTANT).get()
        assert assistant.content == streamed_text
        assert assistant.sources[0]["document_title"] == "Doc"
        assert provider.calls  # the LLM was actually called

    def test_no_context_streams_single_done_event(self, auth_api, user, monkeypatch):
        make_ready_document(user, "Doc", ["unrelated content"])
        conversation = Conversation.objects.create(owner=user)
        provider = patch_provider(monkeypatch, FakeLLMProvider())

        response = auth_api.post(
            stream_url(conversation.pk), {"content": "completely different topic"}
        )

        events = read_sse(response)
        names = [name for name, _ in events]
        assert names == ["done"]
        assert events[0][1]["content"] == NO_CONTEXT_ANSWER
        assert events[0][1]["sources"] == []
        assert len(provider.calls) == 0  # LLM never called without context

    def test_llm_error_yields_error_event_and_persists_nothing(self, auth_api, user, monkeypatch):
        make_ready_document(user, "Doc", ["The capital of France is Paris."])
        conversation = Conversation.objects.create(owner=user)

        class FailingProvider(FakeLLMProvider):
            def generate(self, system, messages):
                raise LLMTransientError("Service unavailable")

        patch_provider(monkeypatch, FailingProvider())

        response = auth_api.post(
            stream_url(conversation.pk), {"content": "What is the capital of France?"}
        )

        events = read_sse(response)
        names = [name for name, _ in events]
        assert "sources" in names
        assert names[-1] == "error"
        assert "unavailable" in events[-1][1]["detail"].lower()
        assert conversation.messages.count() == 0

    def test_stream_is_throttled_by_chat_scope(self, auth_api, user, settings, monkeypatch):
        settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]["chat"] = "1/min"
        make_ready_document(user, "Doc", ["The capital of France is Paris."])
        conversation = Conversation.objects.create(owner=user)
        patch_provider(monkeypatch, FakeLLMProvider())

        first = auth_api.post(
            stream_url(conversation.pk), {"content": "What is the capital of France?"}
        )
        second = auth_api.post(
            stream_url(conversation.pk), {"content": "What is the capital of France?"}
        )

        assert first.status_code == status.HTTP_200_OK
        assert second.status_code == status.HTTP_429_TOO_MANY_REQUESTS

    def test_client_disconnect_keeps_only_the_text_sent(self, user, settings):
        settings.STREAM_CHUNK_SIZE = 5
        make_ready_document(user, "Doc", ["Paris is the capital of France."])
        conversation = Conversation.objects.create(owner=user)
        stream = stream_answer(user, conversation, "Paris", mode="keyword")
        assert next(stream).startswith("event: sources")
        delta = next(stream)
        assert delta.startswith("event: delta")
        sent = json.loads(delta.split("data: ", 1)[1])["text"]
        Conversation.objects.filter(pk=conversation.pk).update(title="My notes")
        stream.close()

        question, answer = conversation.messages.order_by("pk")
        assert question.content == "Paris"
        assert answer.content == sent
        conversation.refresh_from_db()
        assert conversation.title == "My notes"

    def test_validates_payload(self, auth_api, user):
        conversation = Conversation.objects.create(owner=user)
        response = auth_api.post(stream_url(conversation.pk), {})
        assert response.status_code == status.HTTP_400_BAD_REQUEST


class TestProviderStreaming:
    """generate_stream() contracts per provider."""

    def test_fake_provider_streams_chunks_and_meta(self):
        provider = FakeLLMProvider()
        meta = {"model": "", "prompt_tokens": None, "completion_tokens": None}

        deltas = list(provider.generate_stream("sys", [{"role": "user", "content": "hi"}], meta))

        assert deltas
        assert "".join(deltas) == provider.generate("sys", [{"role": "user", "content": "hi"}]).text
        assert meta["model"] == "fake-llm"
        assert meta["prompt_tokens"] > 0
        assert meta["completion_tokens"] > 0

    def test_base_provider_streams_non_streaming_backends(self):
        class PlainProvider(LLMProvider):
            def generate(self, system, messages):
                return LLMResult(text="Yes.", model="plain", prompt_tokens=5, completion_tokens=1)

        meta = {}
        assert "".join(PlainProvider().generate_stream("sys", [], meta)) == "Yes."
        assert meta == {"model": "plain", "prompt_tokens": 5, "completion_tokens": 1}

    def _openai_provider(self, handler) -> OpenAICompatibleLLMProvider:
        return OpenAICompatibleLLMProvider(
            base_url="https://llm.example/v1",
            api_key="k",
            model="g-test",
            timeout=5,
            max_tokens=16,
            transport=httpx.MockTransport(handler),
        )

    def test_openai_stream_parses_deltas_and_usage(self):
        sse_body = (
            'data: {"model":"g-test","choices":[{"delta":{"content":"Hel"}}]}\n\n'
            'data: {"model":"g-test","choices":[{"delta":{"content":"lo"}}]}\n\n'
            'data: {"model":"g-test","choices":[],'
            '"usage":{"prompt_tokens":7,"completion_tokens":2}}\n\n'
            "data: [DONE]\n\n"
        )

        def handler(request):
            assert json.loads(request.content)["stream"] is True
            return httpx.Response(200, content=sse_body.encode())

        provider = self._openai_provider(handler)
        meta = {"model": "", "prompt_tokens": None, "completion_tokens": None}

        deltas = list(provider.generate_stream("sys", [{"role": "user", "content": "q"}], meta))

        assert deltas == ["Hel", "lo"]
        assert meta == {
            "model": "g-test",
            "prompt_tokens": 7,
            "completion_tokens": 2,
        }

    def test_openai_stream_maps_http_error(self):
        def handler(request):
            return httpx.Response(429, json={"error": "slow down"})

        provider = self._openai_provider(handler)
        meta = {}

        with pytest.raises(LLMTransientError):
            list(provider.generate_stream("sys", [{"role": "user", "content": "q"}], meta))

    def test_anthropic_stream_parses_events(self):
        sse_body = (
            'event: message_start\ndata: {"type":"message_start","message":'
            '{"model":"claude-test","usage":{"input_tokens":11}}}\n\n'
            'event: content_block_delta\ndata: {"type":"content_block_delta",'
            '"delta":{"type":"text_delta","text":"Hi"}}\n\n'
            'event: message_delta\ndata: {"type":"message_delta","usage":{"output_tokens":1}}\n\n'
            'event: message_stop\ndata: {"type":"message_stop"}\n\n'
        )

        def handler(request):
            return httpx.Response(200, content=sse_body.encode())

        provider = AnthropicLLMProvider(
            base_url="https://api.anthropic.example",
            api_key="k",
            model="claude-test",
            timeout=5,
            max_tokens=16,
            transport=httpx.MockTransport(handler),
        )
        meta = {"model": "", "prompt_tokens": None, "completion_tokens": None}

        deltas = list(provider.generate_stream("sys", [{"role": "user", "content": "q"}], meta))

        assert deltas == ["Hi"]
        assert meta == {"model": "claude-test", "prompt_tokens": 11, "completion_tokens": 1}


class TestInBandStreamErrors:
    """Regression: error events inside a 200 stream used to be ignored, so a
    truncated answer was persisted and reported as a successful `done`."""

    @staticmethod
    def _anthropic(sse_body: str) -> AnthropicLLMProvider:
        return AnthropicLLMProvider(
            base_url="https://api.anthropic.example",
            api_key="k",
            model="claude-test",
            timeout=5,
            max_tokens=16,
            transport=httpx.MockTransport(lambda request: httpx.Response(200, content=sse_body)),
        )

    @staticmethod
    def _openai(sse_body: str) -> OpenAICompatibleLLMProvider:
        return OpenAICompatibleLLMProvider(
            base_url="https://llm.example/v1",
            api_key="k",
            model="g-test",
            timeout=5,
            max_tokens=16,
            transport=httpx.MockTransport(lambda request: httpx.Response(200, content=sse_body)),
        )

    def test_anthropic_overloaded_error_mid_stream_is_transient(self):
        provider = self._anthropic(
            'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"Par"}}\n\n'
            'event: error\ndata: {"type":"error","error":{"type":"overloaded_error",'
            '"message":"Overloaded; secret prompt text"}}\n\n'
        )
        received = []

        with pytest.raises(LLMTransientError, match="overloaded_error") as excinfo:
            for delta in provider.generate_stream("sys", [{"role": "user", "content": "q"}], {}):
                received.append(delta)

        assert received == ["Par"]
        assert "secret prompt text" not in str(excinfo.value)

    def test_anthropic_invalid_request_error_is_permanent(self):
        provider = self._anthropic(
            'data: {"type":"error","error":{"type":"invalid_request_error","message":"x"}}\n\n'
        )

        with pytest.raises(LLMPermanentError, match="invalid_request_error"):
            list(provider.generate_stream("sys", [{"role": "user", "content": "q"}], {}))

    def test_openai_in_band_error_chunk_raises(self):
        provider = self._openai(
            'data: {"choices":[{"delta":{"content":"Hel"}}]}\n\n'
            'data: {"error":{"message":"CUDA out of memory","code":"server_error"}}\n\n'
        )

        with pytest.raises(LLMTransientError, match="server_error"):
            list(provider.generate_stream("sys", [{"role": "user", "content": "q"}], {}))

    def test_error_type_is_sanitised(self):
        provider = self._openai('data: {"error":{"code":"<script>alert(1)</script>"}}\n\n')

        with pytest.raises(LLMTransientError) as excinfo:
            list(provider.generate_stream("sys", [{"role": "user", "content": "q"}], {}))

        assert "<" not in str(excinfo.value)

    def test_non_object_json_lines_are_ignored(self):
        provider = self._openai(
            'data: [1, 2]\n\ndata: "text"\n\ndata: {"choices":[{"delta":{"content":"ok"}}]}\n\n'
            "data: [DONE]\n\n"
        )

        assert list(provider.generate_stream("sys", [{"role": "user", "content": "q"}], {})) == [
            "ok"
        ]

    def test_mid_stream_error_reaches_client_and_persists_nothing(
        self, auth_api, user, monkeypatch
    ):
        make_ready_document(user, "Doc", ["The capital of France is Paris."])
        conversation = Conversation.objects.create(owner=user)
        patch_provider(
            monkeypatch,
            self._anthropic(
                'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"Pa"}}'
                '\n\ndata: {"type":"error","error":{"type":"overloaded_error"}}\n\n'
            ),
        )

        response = auth_api.post(
            stream_url(conversation.pk), {"content": "What is the capital of France?"}
        )

        names = [name for name, _ in read_sse(response)]
        assert names[-1] == "error"
        assert "done" not in names
        assert conversation.messages.count() == 0

    @pytest.mark.parametrize("backend", ["openai", "anthropic"])
    def test_upstream_eof_is_not_a_completed_answer(self, backend, auth_api, user, monkeypatch):
        if backend == "openai":
            provider = self._openai('data: {"choices":[{"delta":{"content":"Par"}}]}\n\n')
        else:
            provider = self._anthropic(
                'data: {"type":"content_block_delta",'
                '"delta":{"type":"text_delta","text":"Par"}}\n\n'
            )
        make_ready_document(user, "Atlas", ["Paris is in France."])
        conversation = Conversation.objects.create(owner=user)
        patch_provider(monkeypatch, provider)
        response = auth_api.post(
            stream_url(conversation.pk), {"content": "Paris", "mode": "keyword"}
        )
        events = read_sse(response)
        assert [name for name, _ in events] == ["sources", "delta", "error"]
        assert events[1][1]["text"] == "Par"
        assert not conversation.messages.exists()
        conversation.refresh_from_db()
        assert not conversation.title

    @pytest.mark.parametrize(
        "body",
        [
            "data: [DONE]\n\n",
            'data: {"choices":[{"delta":{"content":"partial"}}]}\n\ndata: {bad\n\ndata: [DONE]\n\n',
            'data: {"choices":[{"delta":{"content":"part"},"finish_reason":"length"}]}\n\n'
            "data: [DONE]\n\n",
        ],
    )
    def test_empty_malformed_and_length_limited_answers_are_not_complete(self, body):
        with pytest.raises(LLMTransientError):
            list(self._openai(body).generate_stream("sys", [], {}))

    def test_token_limit_is_not_a_successful_anthropic_stop(self):
        provider = self._anthropic(
            'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"Par"}}\n\n'
            'data: {"type":"message_delta","delta":{"stop_reason":"max_tokens"}}\n\n'
            'data: {"type":"message_stop"}\n\n'
        )
        with pytest.raises(LLMTransientError):
            list(provider.generate_stream("sys", [], {}))

    def test_multiline_frame_and_keepalive(self):
        provider = self._openai(
            ': ping\n\ndata: {"choices":\ndata: [{"delta":{"content":"yes"}}]}\n\ndata: [DONE]\n\n'
        )
        assert list(provider.generate_stream("sys", [], {})) == ["yes"]
