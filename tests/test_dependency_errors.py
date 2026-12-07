"""AI-dependency failures on the request path answer 503/502, never a bare 500.

Regression coverage: an embedding outage during query embedding used to escape
the search and chat views as an unhandled exception, and inside the SSE
endpoint it broke an already-started 200 stream without an error event.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from apps.chat import retrieval
from apps.chat.models import Conversation, Message
from apps.common.ai.embeddings import FakeEmbeddingProvider
from apps.common.exception_handler import SEARCH_FAILED_DETAIL, SEARCH_UNAVAILABLE_DETAIL
from apps.common.exceptions import PermanentProcessingError, TransientProcessingError

pytestmark = pytest.mark.django_db

SEARCH_URL = reverse("chat:search")
PROVIDER_SECRET_TEXT = "upstream said: internal-host-10.0.0.7 quota-key-xyz"


class BrokenEmbeddingProvider(FakeEmbeddingProvider):
    def __init__(self, error: Exception) -> None:
        super().__init__(dimensions=384)
        self.error = error

    def embed(self, texts):
        raise self.error


@pytest.fixture
def broken_embeddings(monkeypatch):
    def install(error: Exception) -> None:
        monkeypatch.setattr(
            retrieval, "get_embedding_provider", lambda: BrokenEmbeddingProvider(error)
        )

    return install


@pytest.fixture
def conversation(user):
    return Conversation.objects.create(owner=user)


class TestSearch:
    def test_transient_embedding_failure_returns_503_with_retry_after(
        self, auth_api, broken_embeddings
    ):
        broken_embeddings(TransientProcessingError(PROVIDER_SECRET_TEXT))

        response = auth_api.post(SEARCH_URL, {"query": "anything", "mode": "vector"}, format="json")

        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert response["Retry-After"] == "5"
        assert response.data["detail"] == SEARCH_UNAVAILABLE_DETAIL

    def test_permanent_embedding_failure_returns_502_without_provider_details(
        self, auth_api, broken_embeddings
    ):
        broken_embeddings(PermanentProcessingError(PROVIDER_SECRET_TEXT))

        response = auth_api.post(SEARCH_URL, {"query": "anything", "mode": "hybrid"}, format="json")

        assert response.status_code == status.HTTP_502_BAD_GATEWAY
        assert response.data["detail"] == SEARCH_FAILED_DETAIL
        assert PROVIDER_SECRET_TEXT not in response.content.decode()

    def test_keyword_mode_does_not_need_the_embedding_service(self, auth_api, broken_embeddings):
        broken_embeddings(TransientProcessingError("down"))

        response = auth_api.post(
            SEARCH_URL, {"query": "anything", "mode": "keyword"}, format="json"
        )

        assert response.status_code == status.HTTP_200_OK


class TestAsk:
    def test_json_answer_returns_503_and_persists_nothing(
        self, auth_api, conversation, broken_embeddings
    ):
        broken_embeddings(TransientProcessingError("down"))
        url = reverse("chat:conversation-messages", args=[conversation.pk])

        response = auth_api.post(url, {"content": "What is new?"}, format="json")

        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert Message.objects.filter(conversation=conversation).count() == 0

    def test_stream_answers_503_before_opening_the_event_stream(
        self, auth_api, conversation, broken_embeddings
    ):
        broken_embeddings(TransientProcessingError("down"))
        url = reverse("chat:conversation-messages-stream", args=[conversation.pk])

        response = auth_api.post(url, {"content": "What is new?"}, format="json")

        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert not response.streaming
        assert response.data["detail"] == SEARCH_UNAVAILABLE_DETAIL
        assert Message.objects.filter(conversation=conversation).count() == 0
