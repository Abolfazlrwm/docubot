"""DRF exception handler: map AI-dependency failures onto honest HTTP statuses.

Retrieval embeds the query on the request path and answers call an LLM, so a
provider outage is an expected runtime condition, not a server bug. Without
this handler an embedding failure escaped the view as an unhandled exception
and the client saw a bare 500.

- transient failures (timeouts, 429, 5xx, model loading) -> 503 + Retry-After
- permanent failures (rejected input, misconfiguration)   -> 502

Embedding error messages can carry provider response text, so clients get a
fixed message and the log line carries only the exception class. LLM error
messages are built from status codes and lengths only (see apps.common.ai.llm)
and are safe to return, which keeps the long-standing response format.
"""

import logging

from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

from apps.common.ai.llm import LLMPermanentError, LLMTransientError
from apps.common.exceptions import PermanentProcessingError, TransientProcessingError

logger = logging.getLogger(__name__)

RETRY_AFTER_SECONDS = 5
SEARCH_UNAVAILABLE_DETAIL = "The search service is temporarily unavailable; please retry."
SEARCH_FAILED_DETAIL = "The search service could not process the request."


def llm_unavailable_detail(exc: Exception) -> str:
    return f"The AI service is temporarily unavailable; please retry. ({exc})"


def llm_rejected_detail(exc: Exception) -> str:
    return f"The AI service rejected the request. ({exc})"


def api_exception_handler(exc, context):
    """DRF's handler first; then the AI-dependency taxonomy; else re-raise (500)."""
    response = drf_exception_handler(exc, context)
    if response is not None:
        return response

    view = context.get("view")
    view_name = type(view).__name__ if view is not None else "unknown view"

    if isinstance(exc, TransientProcessingError):
        logger.warning("Embedding service unavailable in %s (%s)", view_name, type(exc).__name__)
        return _retryable(SEARCH_UNAVAILABLE_DETAIL)
    if isinstance(exc, PermanentProcessingError):
        logger.error("Embedding request failed in %s (%s)", view_name, type(exc).__name__)
        return Response({"detail": SEARCH_FAILED_DETAIL}, status=status.HTTP_502_BAD_GATEWAY)
    if isinstance(exc, LLMTransientError):
        return _retryable(llm_unavailable_detail(exc))
    if isinstance(exc, LLMPermanentError):
        return Response({"detail": llm_rejected_detail(exc)}, status=status.HTTP_502_BAD_GATEWAY)
    return None


def _retryable(detail: str) -> Response:
    return Response(
        {"detail": detail},
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
        headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
    )
