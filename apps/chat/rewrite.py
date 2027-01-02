from django.conf import settings

from apps.common.ai.llm import LLMError, get_llm_provider

REWRITE_SYSTEM_PROMPT = (
    "You turn the last question of a conversation into a question that can be searched for."
)
# One message for everything. A small model that gets the conversation as chat messages
# tends to go on with it and answer the question.
REWRITE_PROMPT = """Conversation:
{conversation}

Last question: {question}

Rewrite the last question so that someone who has not seen the conversation understands it. \
Replace words such as "it", "that" or "the second one" with what they stand for, and add the \
subject if it is missing. Keep the language of the last question. If it starts a new subject, \
repeat it unchanged. Do not answer it. Write only the question."""


def rewrite_question(history: list[dict], question: str) -> str | None:
    """The question in words that make sense without the history, or None without a model."""
    # The offline provider echoes the instruction rather than rewriting the question.
    if not settings.QUERY_REWRITE_ENABLED or settings.LLM_PROVIDER == "fake":
        return None
    conversation = "\n".join(f"{turn['role'].title()}: {turn['content']}" for turn in history)
    prompt = REWRITE_PROMPT.format(conversation=conversation, question=question)
    try:
        result = get_llm_provider().generate(
            system=REWRITE_SYSTEM_PROMPT, messages=[{"role": "user", "content": prompt}]
        )
    except LLMError:
        return None
    rewritten = result.text.strip()
    return rewritten if 0 < len(rewritten) <= settings.REWRITE_MAX_CHARS else None
