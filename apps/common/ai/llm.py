import json
import logging
import re
import threading
from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass

import httpx
from django.conf import settings

logger = logging.getLogger(__name__)


class LLMError(Exception):
    """Base class for LLM failures."""


class LLMTransientError(LLMError):
    """Temporary failure (timeout, connection, 429, 5xx); retry may succeed."""


class LLMIncompleteError(LLMTransientError):
    """The model sent no answer, or stopped in the middle of one."""


class LLMPermanentError(LLMError):
    """The provider rejected the request (auth, bad request); do not retry."""


@dataclass(frozen=True)
class LLMResult:
    text: str
    prompt_tokens: int | None
    completion_tokens: int | None
    model: str


# Streaming contract: generate_stream() yields text deltas and, when the
# backend reports usage, fills the shared `meta` dict (model name + token
# counts) so callers can persist exactly what a non-streaming call would.
Meta = dict  # {"model": str, "prompt_tokens": int | None, "completion_tokens": int | None}


def _chunk_text(text: str, size: int | None = None) -> Iterator[str]:
    """Split text into small deterministic pieces for pseudo-streaming.

    Chunk size follows STREAM_CHUNK_SIZE so ops can tune flush granularity
    without touching code.
    """
    size = size if size is not None else settings.STREAM_CHUNK_SIZE
    return (text[i : i + size] for i in range(0, len(text), size))


def _classify_http_error(provider: str, response: httpx.Response) -> LLMError:
    """Map an HTTP error status onto the transient/permanent contract."""
    if response.status_code == 429 or 500 <= response.status_code < 600:
        return LLMTransientError(f"{provider} unavailable (HTTP {response.status_code}).")
    return LLMPermanentError(f"{provider} rejected the request (HTTP {response.status_code}).")


# In-band stream error types that mean "try again later" rather than "your
# request is invalid". Anthropic names them explicitly; OpenAI-compatible
# servers use free-form codes, where a mid-stream failure is treated as transient.
_TRANSIENT_STREAM_ERRORS = frozenset(
    {"overloaded_error", "api_error", "rate_limit_error", "timeout_error", "server_error"}
)
_SAFE_ERROR_TYPE = re.compile(r"[^A-Za-z0-9_.-]")


def _stream_error(provider: str, error: object, *, default_transient: bool) -> LLMError:
    """Build the exception for an error event received in the middle of a stream.

    Only the provider's short error *type* is echoed (sanitised and clipped);
    the free-text message may quote the prompt and is never surfaced.
    """
    raw_type = ""
    if isinstance(error, dict):
        raw_type = str(error.get("type") or error.get("code") or "")
    error_type = _SAFE_ERROR_TYPE.sub("", raw_type)[:40] or "unknown"
    transient = error_type in _TRANSIENT_STREAM_ERRORS or (
        default_transient and error_type not in {"invalid_request_error", "authentication_error"}
    )
    message = f"{provider} reported an error mid-stream ({error_type})."
    return LLMTransientError(message) if transient else LLMPermanentError(message)


def _whole_answer(text: object, *, cut_off: bool) -> str:
    """Hold a JSON reply to the rules of a stream: part of an answer is not an answer."""
    if cut_off:
        raise LLMIncompleteError("The model stopped before completing the answer.")
    if not isinstance(text, str) or not text.strip():
        raise LLMIncompleteError("The model returned an empty answer.")
    return text


class LLMProvider(ABC):
    """Common interface for chat-completion style backends."""

    @abstractmethod
    def generate(self, system: str, messages: list[dict]) -> LLMResult:
        """Answer `messages` under the `system` prompt."""

    def generate_stream(self, system: str, messages: list[dict], meta: Meta) -> Iterator[str]:
        """Yield the answer as text deltas; fill `meta` with usage when known.

        The default streams a non-streaming answer in chunks, so providers
        without a streaming API still work with the SSE endpoint. Backends
        with real streaming override this.
        """
        result = self.generate(system, messages)
        meta["model"] = result.model
        meta["prompt_tokens"] = result.prompt_tokens
        meta["completion_tokens"] = result.completion_tokens
        yield from _chunk_text(result.text)


class FakeLLMProvider(LLMProvider):
    """Deterministic offline provider: echoes context, cites [1].

    Records every call so tests can inspect the exact system prompt and
    message history the RAG service built.
    """

    def __init__(self, model: str = "fake-llm") -> None:
        self.model = model
        self.calls: list[dict] = []

    def generate(self, system: str, messages: list[dict]) -> LLMResult:
        self.calls.append({"system": system, "messages": [dict(m) for m in messages]})
        user_prompt = next(
            (m["content"] for m in reversed(messages) if m.get("role") == "user"), ""
        )
        context = _first_context_snippet(user_prompt)
        if context:
            text = f"Based on the provided context [1]: {context}"
        else:
            text = f"Echo: {user_prompt[:80]}"
        prompt_tokens = (len(system) + sum(len(m["content"]) for m in messages)) // 4
        return LLMResult(
            text=text,
            prompt_tokens=prompt_tokens,
            completion_tokens=len(text) // 4,
            model=self.model,
        )


def _first_context_snippet(user_prompt: str) -> str:
    """Pull the first context block's text out of the RAG user prompt."""
    match = re.search(r"\[1\][^\[=]+", user_prompt, re.DOTALL)
    if not match:
        return ""
    return match.group(0)[3:].strip()[:120]


# One httpx.Client per (provider class, endpoint, credentials, timeout): providers
# are rebuilt per request/task, but the connection pool behind them is shared so
# RAG calls do not churn sockets. Per-call transports (MockTransport in tests)
# bypass the cache entirely.
_HTTP_CLIENTS: dict[tuple, httpx.Client] = {}
_HTTP_CLIENTS_LOCK = threading.Lock()


class _HttpLLMProvider(LLMProvider):
    """Shared plumbing for the HTTP-based providers."""

    provider_name = "llm"
    _path = ""

    def __init__(self, *, base_url, api_key, model, timeout, max_tokens, transport=None):
        self._model = model
        self._max_tokens = max_tokens
        if transport is None:
            cache_key = (type(self).__name__, base_url, api_key, timeout)
            with _HTTP_CLIENTS_LOCK:
                client = _HTTP_CLIENTS.get(cache_key)
                if client is None or client.is_closed:
                    client = self._build_client(base_url, api_key, timeout, None)
                    _HTTP_CLIENTS[cache_key] = client
            self._client = client
        else:
            self._client = self._build_client(base_url, api_key, timeout, transport)

    def _build_client(self, base_url, api_key, timeout, transport):
        raise NotImplementedError

    def generate(self, system: str, messages: list[dict]) -> LLMResult:
        payload = self._build_payload(system, messages)
        try:
            response = self._client.post(self._path, json=payload)
        except httpx.TimeoutException as exc:
            raise LLMTransientError(f"{self.provider_name} timed out after request.") from exc
        except httpx.HTTPError as exc:  # connect/read/transport problems
            raise LLMTransientError(
                f"{self.provider_name} request failed ({type(exc).__name__})."
            ) from exc
        if response.is_error:
            error = _classify_http_error(self.provider_name, response)
            logger.warning(
                "%s returned HTTP %s for model %s (prompt %d chars, %d messages)",
                self.provider_name,
                response.status_code,
                self._model,
                len(system),
                len(messages),
            )
            raise error
        return self._parse_response(response)

    def generate_stream(self, system: str, messages: list[dict], meta: Meta) -> Iterator[str]:
        """Yield text deltas from the backend's own SSE stream."""
        payload = self._build_payload(system, messages)
        payload["stream"] = True
        try:
            with self._client.stream("POST", self._path, json=payload) as response:
                if response.is_error:
                    response.read()
                    raise _classify_http_error(self.provider_name, response)
                has_text = False
                for delta in self._parse_stream(response, meta):
                    if not isinstance(delta, str):
                        raise LLMTransientError("The model sent an invalid text fragment.")
                    if delta.strip():
                        has_text = True
                    yield delta
                if not has_text:
                    raise LLMIncompleteError("The model returned an empty answer.")
        except httpx.TimeoutException as exc:
            raise LLMTransientError(f"{self.provider_name} timed out mid-stream.") from exc
        except httpx.HTTPError as exc:
            raise LLMTransientError(
                f"{self.provider_name} stream failed ({type(exc).__name__})."
            ) from exc

    def _parse_stream(self, response: httpx.Response, meta: Meta) -> Iterator[str]:
        raise NotImplementedError

    def _build_payload(self, system: str, messages: list[dict]) -> dict:
        raise NotImplementedError

    def _parse_response(self, response: httpx.Response) -> LLMResult:
        raise NotImplementedError


def _sse_payloads(response: httpx.Response) -> Iterator[str]:
    # One event can span several data lines. Comments and keepalives carry no text.
    lines = []
    for line in response.iter_lines():
        if line.startswith("data:"):
            lines.append(line.removeprefix("data:").removeprefix(" "))
        elif not line and lines:
            payload = "\n".join(lines).strip()
            lines.clear()
            if payload:
                yield payload
    if lines:
        yield "\n".join(lines).strip()


def _stream_event(payload: str) -> dict:
    try:
        event = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise LLMTransientError("The model sent an invalid stream event.") from exc
    return event if isinstance(event, dict) else {}


class OpenAICompatibleLLMProvider(_HttpLLMProvider):
    """Any OpenAI-compatible POST /chat/completions endpoint."""

    provider_name = "openai-compatible"
    _path = "/chat/completions"
    _cut_off = ("length", "content_filter")

    def _build_client(self, base_url, api_key, timeout, transport):
        return httpx.Client(
            base_url=base_url,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
            transport=transport,
        )

    def _build_payload(self, system, messages):
        return {
            "model": self._model,
            "max_tokens": self._max_tokens,
            "messages": [{"role": "system", "content": system}, *messages],
        }

    def _parse_response(self, response):
        try:
            data = response.json()
        except ValueError as exc:
            raise LLMPermanentError(
                f"{self.provider_name} returned a non-JSON response body."
            ) from exc
        try:
            choice = data["choices"][0]
            text = choice["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise LLMPermanentError(
                f"{self.provider_name} returned an unexpected response shape."
            ) from None
        usage = data.get("usage") or {}
        return LLMResult(
            text=_whole_answer(text, cut_off=choice.get("finish_reason") in self._cut_off),
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
            model=data.get("model") or self._model,
        )

    def _parse_stream(self, response, meta):
        for payload in _sse_payloads(response):
            if payload == "[DONE]":
                return
            chunk = _stream_event(payload)
            if chunk.get("error"):
                raise _stream_error(self.provider_name, chunk["error"], default_transient=True)
            usage = chunk.get("usage")
            if isinstance(usage, dict):
                meta["prompt_tokens"] = usage.get("prompt_tokens")
                meta["completion_tokens"] = usage.get("completion_tokens")
            if chunk.get("model"):
                meta["model"] = chunk["model"]
            choices = chunk.get("choices")
            if not choices:  # Usage may arrive in its own event before [DONE].
                continue
            if not isinstance(choices, list) or not isinstance(choices[0], dict):
                raise LLMTransientError("The model sent an invalid choice.")
            choice = choices[0]
            if choice.get("finish_reason") in self._cut_off:
                raise LLMIncompleteError("The model stopped before completing the answer.")
            delta = choice.get("delta") or {}
            if not isinstance(delta, dict):
                raise LLMTransientError("The model sent an invalid delta.")
            if delta.get("content"):
                yield delta["content"]
        raise LLMTransientError("The model stream ended before [DONE].")


class AnthropicLLMProvider(_HttpLLMProvider):
    """POST /v1/messages on api.anthropic.com."""

    provider_name = "anthropic"
    _path = "/v1/messages"
    _cut_off = ("max_tokens", "model_context_window_exceeded")

    def _build_client(self, base_url, api_key, timeout, transport):
        return httpx.Client(
            base_url=base_url,
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
            },
            timeout=timeout,
            transport=transport,
        )

    def _build_payload(self, system, messages):
        return {
            "model": self._model,
            "max_tokens": self._max_tokens,
            "system": system,
            "messages": messages,
        }

    def _parse_response(self, response):
        try:
            data = response.json()
        except ValueError as exc:
            raise LLMPermanentError(
                f"{self.provider_name} returned a non-JSON response body."
            ) from exc
        blocks = data.get("content")
        if not isinstance(blocks, list):
            raise LLMPermanentError(f"{self.provider_name} returned an unexpected response shape.")
        usage = data.get("usage") or {}
        text = "".join(
            block["text"]
            for block in blocks
            if isinstance(block, dict) and block.get("type") == "text"
        )
        return LLMResult(
            text=_whole_answer(text, cut_off=data.get("stop_reason") in self._cut_off),
            prompt_tokens=usage.get("input_tokens"),
            completion_tokens=usage.get("output_tokens"),
            model=data.get("model") or self._model,
        )

    def _parse_stream(self, response, meta):
        for payload in _sse_payloads(response):
            event = _stream_event(payload)
            event_type = event.get("type")
            if event_type == "message_stop":
                return
            if event_type == "error":
                raise _stream_error(self.provider_name, event.get("error"), default_transient=False)
            if event_type == "message_start":
                message = event.get("message") or {}
                if not isinstance(message, dict):
                    raise LLMTransientError("The model sent an invalid message.")
                usage = message.get("usage")
                if isinstance(usage, dict):
                    meta["prompt_tokens"] = usage.get("input_tokens")
                if message.get("model"):
                    meta["model"] = message["model"]
            elif event_type in ("content_block_delta", "message_delta"):
                delta = event.get("delta") or {}
                if not isinstance(delta, dict):
                    raise LLMTransientError("The model sent an invalid delta.")
                if delta.get("stop_reason") in self._cut_off:
                    raise LLMIncompleteError("The model stopped before completing the answer.")
                if delta.get("type") == "text_delta" and delta.get("text"):
                    yield delta["text"]
                usage = event.get("usage")
                if isinstance(usage, dict) and usage.get("output_tokens") is not None:
                    meta["completion_tokens"] = usage["output_tokens"]
        raise LLMTransientError("The model stream ended before message_stop.")


def get_llm_provider() -> LLMProvider:
    """Build the provider selected by the LLM_PROVIDER setting."""
    provider = settings.LLM_PROVIDER
    if provider == "fake":
        return FakeLLMProvider()
    if provider == "openai":
        return OpenAICompatibleLLMProvider(
            base_url=settings.LLM_BASE_URL or "https://api.openai.com/v1",
            api_key=settings.LLM_API_KEY,
            model=settings.LLM_MODEL,
            timeout=settings.LLM_TIMEOUT_SECONDS,
            max_tokens=settings.LLM_MAX_TOKENS,
        )
    if provider == "anthropic":
        return AnthropicLLMProvider(
            base_url=settings.LLM_BASE_URL or "https://api.anthropic.com",
            api_key=settings.LLM_API_KEY,
            model=settings.LLM_MODEL,
            timeout=settings.LLM_TIMEOUT_SECONDS,
            max_tokens=settings.LLM_MAX_TOKENS,
        )
    raise LLMPermanentError(f"Unknown LLM_PROVIDER '{provider}'.")
