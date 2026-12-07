"""Request correlation: one id per request, on the response and on every log line.

A reverse proxy or client may send ``X-Request-ID``; a well-formed value is
kept so the id can be followed across services, anything else (missing,
too long, unusual characters that could forge log lines) is replaced with a
fresh uuid4 hex. The id is stored in a ContextVar, so ``RequestIDLogFilter``
can stamp it onto every log record emitted while the request is handled,
including records from deep inside services and provider clients.
"""

import logging
import re
import uuid
from contextvars import ContextVar

REQUEST_ID_HEADER = "X-Request-ID"
_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
_NO_REQUEST = "-"

_current_request_id: ContextVar[str] = ContextVar("request_id", default=_NO_REQUEST)


def get_request_id() -> str:
    """The id of the request being handled, or "-" outside a request."""
    return _current_request_id.get()


def _accept_or_generate(incoming: str | None) -> str:
    if incoming and _VALID_REQUEST_ID.match(incoming):
        return incoming
    return uuid.uuid4().hex


class RequestIDMiddleware:
    """Assign ``request.request_id`` and echo it in the ``X-Request-ID`` header."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request_id = _accept_or_generate(request.headers.get(REQUEST_ID_HEADER))
        request.request_id = request_id
        token = _current_request_id.set(request_id)
        try:
            response = self.get_response(request)
        finally:
            _current_request_id.reset(token)
        response[REQUEST_ID_HEADER] = request_id
        if getattr(response, "streaming", False):
            # SSE bodies are generated after this middleware returns; keep the
            # id in context while the server iterates the stream.
            response.streaming_content = _with_request_id(response.streaming_content, request_id)
        return response


def _with_request_id(chunks, request_id: str):
    token = _current_request_id.set(request_id)
    try:
        yield from chunks
    finally:
        _current_request_id.reset(token)


# --- Celery propagation ------------------------------------------------------
# The id travels as a task header, so the worker's log lines for a document
# carry the id of the upload request that queued it.
CELERY_HEADER = "request_id"


def attach_request_id_to_task(headers=None, **kwargs):
    """``before_task_publish`` handler: copy the current id into the headers."""
    request_id = get_request_id()
    if headers is not None and request_id != _NO_REQUEST:
        headers.setdefault(CELERY_HEADER, request_id)


_TOKEN_ATTRIBUTE = "_request_id_token"


def bind_request_id_for_task(task=None, **kwargs):
    """``task_prerun`` handler: restore the publishing request's id.

    Only a well-formed id that arrived with the message is bound. Eager tasks
    run inside the request thread and already see its id, so nothing changes.
    """
    request = getattr(task, "request", None)
    if request is None:
        return
    incoming = getattr(request, CELERY_HEADER, None) or (
        getattr(request, "headers", None) or {}
    ).get(CELERY_HEADER)
    if incoming and _VALID_REQUEST_ID.match(incoming):
        setattr(request, _TOKEN_ATTRIBUTE, _current_request_id.set(incoming))


def clear_request_id_after_task(task=None, **kwargs):
    """``task_postrun`` handler: undo the binding (worker threads are reused)."""
    request = getattr(task, "request", None)
    token = getattr(request, _TOKEN_ATTRIBUTE, None)
    if token is not None:
        _current_request_id.reset(token)
        setattr(request, _TOKEN_ATTRIBUTE, None)


class RequestIDLogFilter(logging.Filter):
    """Expose the current request id to formatters as ``%(request_id)s``."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_request_id()
        return True
