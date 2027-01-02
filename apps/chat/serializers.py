from django.conf import settings
from rest_framework import serializers

from apps.chat.models import Conversation, Message
from apps.chat.retrieval import MODES, RetrievedChunk

# Upper bound on the document filter of one search/ask request. Without it a
# client could post millions of ids and force a giant IN (...) list into the
# retrieval query.
MAX_DOCUMENT_FILTER = 100


def document_ids_field() -> serializers.ListField:
    return serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        required=False,
        allow_empty=True,
        max_length=MAX_DOCUMENT_FILTER,
        help_text=f"Restrict retrieval to these document ids (at most {MAX_DOCUMENT_FILTER}).",
    )


class SearchRequestSerializer(serializers.Serializer):
    query = serializers.CharField()
    top_k = serializers.IntegerField(required=False, min_value=1)
    mode = serializers.ChoiceField(choices=MODES, required=False, allow_null=True)
    document_ids = document_ids_field()

    def validate_query(self, value: str) -> str:
        # Read at validation time so tests and ops can tune the setting without
        # a process restart (a class-level max_length would freeze it at import).
        max_length = settings.QUERY_MAX_LENGTH
        if len(value) > max_length:
            raise serializers.ValidationError(
                f"Query is too long ({len(value)} characters). Maximum is {max_length}."
            )
        return value

    def validate_top_k(self, value: int | None) -> int | None:
        if value is not None and value > settings.RETRIEVAL_MAX_TOP_K:
            raise serializers.ValidationError(
                f"top_k may not exceed {settings.RETRIEVAL_MAX_TOP_K}."
            )
        return value


class SearchResultSerializer(serializers.Serializer):
    document_id = serializers.IntegerField()
    document_title = serializers.CharField()
    chunk_index = serializers.IntegerField()
    page = serializers.IntegerField(allow_null=True)
    content = serializers.CharField()
    score = serializers.FloatField()
    match = serializers.ChoiceField(choices=("vector", "keyword", "both"))

    @classmethod
    def from_retrieved(cls, retrieved: RetrievedChunk) -> dict:
        return {
            "document_id": retrieved.document_id,
            "document_title": retrieved.document_title,
            "chunk_index": retrieved.chunk_index,
            "page": retrieved.page,
            "content": retrieved.content,
            "score": retrieved.score,
            "match": retrieved.match,
        }


class ConversationSerializer(serializers.ModelSerializer):
    message_count = serializers.IntegerField(read_only=True)  # from a queryset annotation

    class Meta:
        model = Conversation
        fields = ("id", "title", "message_count", "created_at", "updated_at")
        read_only_fields = ("id", "created_at", "updated_at")

    def validate_title(self, value: str) -> str:
        return " ".join(value.split())  # one clean line; the sidebar shows it verbatim


class MessageSerializer(serializers.ModelSerializer):
    # The sources the answer actually cited, resolved from the [n] markers in
    # the content — not just everything that was in the context window.
    citations = serializers.SerializerMethodField()

    class Meta:
        model = Message
        fields = (
            "id",
            "role",
            "content",
            "search_query",
            "sources",
            "citations",
            "rating",
            "rating_comment",
            "rated_at",
            "model",
            "prompt_tokens",
            "completion_tokens",
            "created_at",
        )

    def get_citations(self, message: Message) -> list[dict]:
        from apps.chat.services import extract_citations  # local import: services imports models

        if message.role != Message.Role.ASSISTANT:
            return []
        return extract_citations(message.content, message.sources)


class MessageFeedbackSerializer(serializers.Serializer):
    """Thumbs up/down on an assistant answer, with optional context."""

    rating = serializers.ChoiceField(choices=Message.Rating.choices)
    comment = serializers.CharField(required=False, allow_blank=True, max_length=1000)


class AskSerializer(serializers.Serializer):
    content = serializers.CharField()
    mode = serializers.ChoiceField(choices=MODES, required=False, allow_null=True)
    document_ids = document_ids_field()

    def validate_content(self, value: str) -> str:
        # Same live setting as the search endpoint, so ops tune both limits
        # in one place (a class-level max_length would freeze it at import).
        max_length = settings.QUERY_MAX_LENGTH
        if len(value) > max_length:
            raise serializers.ValidationError(
                f"Question is too long ({len(value)} characters). Maximum is {max_length}."
            )
        return value
