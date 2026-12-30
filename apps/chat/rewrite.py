from django.conf import settings

from apps.chat.models import Conversation
from apps.common.ai.llm import LLMError, get_llm_provider

REWRITE_SYSTEM_PROMPT = """You rewrite the user's latest question as one standalone search query.

Rules:
1. Use the conversation history only to resolve pronouns and ellipsis
   ("it", "that", "the second one"). Do not answer the question.
2. Output ONLY the rewritten query: no explanations, no quotes, no preamble.
3. Keep the user's language.
4. If the question is already standalone, output it unchanged."""


def rewrite_question(conversation: Conversation, question: str) -> str:
    # The offline provider echoes the instruction rather than rewriting the question.
    if not settings.QUERY_REWRITE_ENABLED or settings.LLM_PROVIDER == "fake":
        return question
    history = conversation.recent_messages(settings.QUERY_REWRITE_MAX_HISTORY)
    if not history:
        return question
    try:
        result = get_llm_provider().generate(
            system=REWRITE_SYSTEM_PROMPT,
            messages=[
                *history,
                {"role": "user", "content": f"Question to rewrite: {question}"},
            ],
        )
    except LLMError:
        return question
    rewritten = result.text.strip()
    if not rewritten or len(rewritten) > settings.REWRITE_MAX_CHARS:
        return question
    return rewritten
