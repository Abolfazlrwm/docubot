"""Conversation export: a portable, citation-preserving transcript.

Answers are only as useful as their provenance, so an exported transcript keeps
each assistant answer together with the sources it actually cited (document,
page, snippet) — exactly what MessageSerializer exposes as ``citations``.
Rendering is a pure function of model instances: no HTTP, easy to test.
"""

from collections.abc import Iterable

from apps.chat.models import Conversation, Message
from apps.chat.services import extract_citations

MARKDOWN = "markdown"
JSON = "json"
FORMATS = (MARKDOWN, JSON)

_ROLE_LABELS = {Message.Role.USER: "You", Message.Role.ASSISTANT: "DocuBot"}


def conversation_title(conversation: Conversation) -> str:
    return conversation.title or f"Conversation {conversation.pk}"


def render_markdown(conversation: Conversation, messages: Iterable[Message]) -> str:
    """Render a conversation as Markdown, citations listed under each answer."""
    lines = [
        f"# {_single_line(conversation_title(conversation))}",
        "",
        f"_Exported from DocuBot · started {conversation.created_at:%Y-%m-%d %H:%M} UTC_",
        "",
    ]
    for message in messages:
        label = _ROLE_LABELS.get(message.role, message.role)
        lines += [f"## {label}", "", message.content.strip(), ""]
        if message.role != Message.Role.ASSISTANT:
            continue
        citations = extract_citations(message.content, message.sources)
        if citations:
            lines.append("**Sources**")
            lines.append("")
            for citation in citations:
                lines.append(f"- [{citation['number']}] {_source_label(citation)}")
            lines.append("")
        if message.rating:
            lines += [f"_Feedback: {message.rating}_", ""]
    return "\n".join(lines).rstrip() + "\n"


def _source_label(source: dict) -> str:
    title = _single_line(str(source.get("document_title") or "Untitled document"))
    page = source.get("page")
    return f"{title}, p. {page}" if page else title


def _single_line(value: str) -> str:
    """Headings and list items must not be broken open by embedded newlines."""
    return " ".join(value.split())
