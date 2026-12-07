"""Conversation rename and export, plus the bounded document filter."""

import pytest
from django.urls import reverse
from rest_framework import status

from apps.chat.export import render_markdown
from apps.chat.models import Conversation, Message
from apps.chat.serializers import MAX_DOCUMENT_FILTER
from tests.factories import UserFactory

pytestmark = pytest.mark.django_db

SOURCES = [
    {"document_id": 1, "document_title": "Handbook", "chunk_index": 0, "page": 4,
     "score": 0.9, "snippet": "Vacation is 25 days."},
    {"document_id": 2, "document_title": "Policy\nv2", "chunk_index": 3, "page": None,
     "score": 0.5, "snippet": "Unused."},
]  # fmt: skip


def detail_url(pk):
    return reverse("chat:conversation-detail", args=[pk])


def export_url(pk, as_format=None):
    url = reverse("chat:conversation-export", args=[pk])
    return f"{url}?as={as_format}" if as_format else url


@pytest.fixture
def conversation(user):
    conversation = Conversation.objects.create(owner=user, title="Leave questions")
    Message.objects.create(conversation=conversation, role="user", content="How much leave?")
    Message.objects.create(
        conversation=conversation,
        role="assistant",
        content="You get 25 days [1]. Ignore [7].",
        sources=SOURCES,
        model="fake-llm",
        rating="up",
    )
    return conversation


class TestRename:
    def test_owner_can_rename(self, auth_api, conversation):
        response = auth_api.patch(
            detail_url(conversation.pk), {"title": "  Annual\nleave  "}, format="json"
        )

        assert response.status_code == status.HTTP_200_OK
        assert response.data["title"] == "Annual leave"
        assert response.data["message_count"] == 2
        conversation.refresh_from_db()
        assert conversation.title == "Annual leave"

    def test_other_users_conversation_is_404(self, auth_api):
        foreign = Conversation.objects.create(owner=UserFactory(), title="theirs")

        response = auth_api.patch(detail_url(foreign.pk), {"title": "mine now"}, format="json")

        assert response.status_code == status.HTTP_404_NOT_FOUND
        foreign.refresh_from_db()
        assert foreign.title == "theirs"

    def test_title_length_is_validated(self, auth_api, conversation):
        response = auth_api.patch(detail_url(conversation.pk), {"title": "x" * 256}, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST


class TestExport:
    def test_markdown_export_keeps_cited_sources_only(self, auth_api, conversation):
        response = auth_api.get(export_url(conversation.pk))

        assert response.status_code == status.HTTP_200_OK
        assert response["Content-Type"] == "text/markdown; charset=utf-8"
        assert (
            response["Content-Disposition"]
            == f'attachment; filename="docubot-conversation-{conversation.pk}.md"'
        )
        body = response.content.decode()
        assert body.startswith("# Leave questions\n")
        assert "## You\n\nHow much leave?" in body
        assert "- [1] Handbook, p. 4" in body
        assert "[2]" not in body  # in the context window but never cited
        assert "_Feedback: up_" in body

    def test_json_export(self, auth_api, conversation):
        response = auth_api.get(export_url(conversation.pk, "json"))

        assert response.status_code == status.HTTP_200_OK
        assert response.data["conversation"]["title"] == "Leave questions"
        assert [m["role"] for m in response.data["messages"]] == ["user", "assistant"]
        assert response.data["messages"][1]["citations"][0]["page"] == 4

    def test_unknown_format_is_rejected(self, auth_api, conversation):
        response = auth_api.get(export_url(conversation.pk, "pdf"))

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_other_users_conversation_is_404(self, auth_api):
        foreign = Conversation.objects.create(owner=UserFactory())

        assert auth_api.get(export_url(foreign.pk)).status_code == status.HTTP_404_NOT_FOUND

    def test_requires_authentication(self, api, conversation):
        assert api.get(export_url(conversation.pk)).status_code == status.HTTP_401_UNAUTHORIZED

    def test_markdown_flattens_multiline_titles(self, user):
        conversation = Conversation.objects.create(owner=user, title="")
        message = Message(
            conversation=conversation, role="assistant", content="See [2].", sources=SOURCES
        )

        body = render_markdown(conversation, [message])

        assert body.startswith(f"# Conversation {conversation.pk}\n")
        assert "- [2] Policy v2\n" in body


class TestDocumentFilterBound:
    """Regression: document_ids was unbounded, allowing a huge IN (...) list."""

    def test_search_rejects_oversized_document_filter(self, auth_api):
        payload = {"query": "x", "document_ids": list(range(1, MAX_DOCUMENT_FILTER + 2))}

        response = auth_api.post(reverse("chat:search"), payload, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "document_ids" in response.data

    def test_ask_rejects_oversized_document_filter(self, auth_api, conversation):
        payload = {"content": "x", "document_ids": list(range(1, MAX_DOCUMENT_FILTER + 2))}

        response = auth_api.post(
            reverse("chat:conversation-messages", args=[conversation.pk]), payload, format="json"
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert conversation.messages.count() == 2

    def test_non_positive_ids_are_rejected(self, auth_api):
        payload = {"query": "x", "document_ids": [0]}

        response = auth_api.post(reverse("chat:search"), payload, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_filter_at_the_limit_is_accepted(self, auth_api):
        payload = {"query": "x", "document_ids": list(range(1, MAX_DOCUMENT_FILTER + 1))}

        response = auth_api.post(reverse("chat:search"), payload, format="json")

        assert response.status_code == status.HTTP_200_OK
