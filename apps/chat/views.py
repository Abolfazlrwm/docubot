from django.conf import settings
from django.db.models import Count
from django.http import HttpResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import generics, mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.apikeys.throttling import APIKeyRateThrottle
from apps.chat import export as conversation_export
from apps.chat import retrieval, services
from apps.chat.models import Conversation, Message
from apps.chat.serializers import (
    AskSerializer,
    ConversationSerializer,
    MessageFeedbackSerializer,
    MessageSerializer,
    SearchRequestSerializer,
    SearchResultSerializer,
)
from apps.common.throttling import WriteMethodsRateThrottle


class SearchView(APIView):
    """Semantic search over the authenticated user's ready documents."""

    throttle_classes = [ScopedRateThrottle, APIKeyRateThrottle]
    throttle_scope = "search"
    # Search is a read despite its POST verb; read-scope API keys may use it.
    read_scope_allows_post = True

    @extend_schema(
        tags=["search"],
        summary="Semantic search in my documents",
        request=SearchRequestSerializer,
        responses=SearchResultSerializer(many=True),
    )
    def post(self, request):
        request_serializer = SearchRequestSerializer(data=request.data)
        request_serializer.is_valid(raise_exception=True)
        data = request_serializer.validated_data

        results = retrieval.retrieve(
            request.user,
            data["query"],
            top_k=data.get("top_k"),
            document_ids=data.get("document_ids"),
            mode=data.get("mode") or settings.SEARCH_MODE,
        )
        output = SearchResultSerializer(
            [SearchResultSerializer.from_retrieved(result) for result in results], many=True
        )
        return Response(output.data, status=status.HTTP_200_OK)


@extend_schema_view(
    list=extend_schema(summary="List my conversations", tags=["chat"]),
    create=extend_schema(summary="Create a conversation", tags=["chat"]),
    retrieve=extend_schema(summary="Get one of my conversations", tags=["chat"]),
    partial_update=extend_schema(summary="Rename one of my conversations", tags=["chat"]),
    update=extend_schema(summary="Replace a conversation's editable fields", tags=["chat"]),
    destroy=extend_schema(summary="Delete one of my conversations", tags=["chat"]),
)
class ConversationViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = ConversationSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):  # schema generation, no user
            return Conversation.objects.none()
        # The Count annotation disables Meta.ordering, so order explicitly:
        # stable pagination and least-recently-active conversations sink.
        return (
            Conversation.objects.filter(owner=self.request.user)
            .annotate(message_count=Count("messages"))
            .order_by("-updated_at", "-id")
        )

    def perform_create(self, serializer):
        # The owner always comes from the authenticated request, never the payload.
        serializer.save(owner=self.request.user)

    @extend_schema(
        summary="Export a conversation (Markdown or JSON)",
        description=(
            "Downloads the full transcript. Every assistant answer keeps the sources it "
            "actually cited (document, page). `as=markdown` (default) returns a "
            "`text/markdown` attachment, `as=json` the conversation plus serialized messages."
        ),
        parameters=[
            OpenApiParameter(
                "as",
                OpenApiTypes.STR,
                enum=list(conversation_export.FORMATS),
                default=conversation_export.MARKDOWN,
            )
        ],
        responses={
            (200, "text/markdown"): OpenApiTypes.STR,
            (200, "application/json"): OpenApiTypes.OBJECT,
        },
        tags=["chat"],
    )
    @action(detail=True, methods=["get"])
    def export(self, request, *args, **kwargs):
        conversation = self.get_object()
        export_format = request.query_params.get("as", conversation_export.MARKDOWN)
        if export_format not in conversation_export.FORMATS:
            choices = ", ".join(conversation_export.FORMATS)
            return Response(
                {"as": f"Unsupported export format. Choose one of: {choices}."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        messages = list(conversation.messages.order_by("created_at", "id"))
        if export_format == conversation_export.JSON:
            return Response(
                {
                    "conversation": ConversationSerializer(conversation).data,
                    "messages": MessageSerializer(messages, many=True).data,
                }
            )
        response = HttpResponse(
            conversation_export.render_markdown(conversation, messages),
            content_type="text/markdown; charset=utf-8",
        )
        response["Content-Disposition"] = (
            f'attachment; filename="docubot-conversation-{conversation.pk}.md"'
        )
        return response


@extend_schema_view(
    list=extend_schema(summary="List a conversation's messages", tags=["chat"]),
    create=extend_schema(
        summary="Ask a question in a conversation",
        description="Creates the user message, runs RAG and returns the assistant message.",
        request=AskSerializer,
        responses=MessageSerializer,
        tags=["chat"],
    ),
)
class MessageListCreateView(generics.ListCreateAPIView):
    """GET: chronological history. POST: ask a question, get the assistant reply."""

    throttle_classes = [WriteMethodsRateThrottle, APIKeyRateThrottle]
    throttle_scope = "chat"

    def get_serializer_class(self):
        return AskSerializer if self.request.method == "POST" else MessageSerializer

    def get_conversation(self) -> Conversation:
        # Owner-scoped: another user's conversation id 404s like a nonexistent one.
        return get_object_or_404(
            Conversation, pk=self.kwargs["conversation_pk"], owner=self.request.user
        )

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):  # schema generation, no user
            return Message.objects.none()
        return Message.objects.filter(conversation=self.get_conversation()).order_by(
            "created_at", "id"
        )

    def create(self, request, *args, **kwargs):
        conversation = self.get_conversation()
        input_serializer = AskSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)

        # LLM and embedding failures propagate to the project exception handler
        # (apps.common.exception_handler), which answers 503 or 502.
        assistant_message = services.ask_question(
            request.user,
            conversation,
            input_serializer.validated_data["content"],
            document_ids=input_serializer.validated_data.get("document_ids"),
            mode=input_serializer.validated_data.get("mode"),
        )

        output = MessageSerializer(assistant_message)
        headers = self.get_success_headers(output.data)
        return Response(output.data, status=status.HTTP_201_CREATED, headers=headers)


class _NotRateableError(Exception):
    """Raised when feedback targets a message that cannot carry a rating."""


@extend_schema(
    summary="Rate an answer",
    description=(
        "Attach user feedback to one assistant message: `rating` is `up` or "
        "`down`, with an optional `comment`. POST again to change the rating, "
        "DELETE to clear it. Only the conversation owner can rate, and only "
        "assistant messages accept feedback."
    ),
    request=MessageFeedbackSerializer,
    responses=MessageSerializer,
    tags=["chat"],
)
class MessageFeedbackView(APIView):
    """POST: set/update the rating; DELETE: clear it."""

    throttle_classes = [WriteMethodsRateThrottle, APIKeyRateThrottle]
    throttle_scope = "chat"

    def _get_message(self, request, conversation_pk: int, message_pk: int) -> Message:
        # Owner-scoped: another user's conversation or message 404s like a
        # nonexistent one.
        return get_object_or_404(
            Message,
            pk=message_pk,
            conversation_id=conversation_pk,
            conversation__owner=request.user,
        )

    def _get_rated_message(self, request, conversation_pk: int, message_pk: int) -> Message:
        message = self._get_message(request, conversation_pk, message_pk)
        if message.role != Message.Role.ASSISTANT:
            raise _NotRateableError
        return message

    def post(self, request, conversation_pk: int, message_pk: int):
        try:
            message = self._get_rated_message(request, conversation_pk, message_pk)
        except _NotRateableError:
            return Response(
                {"detail": "Only assistant messages can be rated."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        serializer = MessageFeedbackSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        message.rating = serializer.validated_data["rating"]
        message.rating_comment = serializer.validated_data.get("comment", "")
        message.rated_at = timezone.now()
        message.save(update_fields=["rating", "rating_comment", "rated_at"])
        return Response(MessageSerializer(message).data, status=status.HTTP_200_OK)

    def delete(self, request, conversation_pk: int, message_pk: int):
        try:
            message = self._get_rated_message(request, conversation_pk, message_pk)
        except _NotRateableError:
            return Response(
                {"detail": "Only assistant messages can be rated."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        message.rating = ""
        message.rating_comment = ""
        message.rated_at = None
        message.save(update_fields=["rating", "rating_comment", "rated_at"])
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema(
    summary="Ask a question and stream the answer (Server-Sent Events)",
    description=(
        "Same RAG turn as the JSON endpoint, but the answer arrives as an "
        "event stream: `sources`, repeated `delta` events, then `done`. "
        "A failing LLM produces an `error` event; the turn is then not persisted."
    ),
    request=AskSerializer,
    responses={(200, "text/event-stream"): MessageSerializer},
    tags=["chat"],
)
class MessageStreamView(APIView):
    """POST: ask a question, stream the answer as text/event-stream."""

    throttle_classes = [WriteMethodsRateThrottle, APIKeyRateThrottle]
    throttle_scope = "chat"

    def post(self, request, conversation_pk: int):
        conversation = get_object_or_404(Conversation, pk=conversation_pk, owner=request.user)
        input_serializer = AskSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        data = input_serializer.validated_data

        generator = services.stream_answer(
            request.user,
            conversation,
            data["content"],
            document_ids=data.get("document_ids"),
            mode=data.get("mode"),
        )
        return StreamingHttpResponse(
            generator,
            content_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",  # nginx: do not buffer the stream
            },
        )
