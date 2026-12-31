from django.conf import settings
from django.core.checks import Error

from apps.chat.ranking import MODES

CHOICES = {
    "SEARCH_MODE": MODES,
    "RETRIEVAL_MODE": MODES,
    "EMBEDDING_PROVIDER": ("local", "fake", "openai"),
    "LLM_PROVIDER": ("fake", "openai", "anthropic"),
}


def check_choices(app_configs, **kwargs):
    """Stop a misspelled mode or provider at startup, before a request hits it."""
    return [
        Error(
            f"{name} is {getattr(settings, name)!r}. Use one of: {', '.join(choices)}.",
            id="docubot.E001",
        )
        for name, choices in CHOICES.items()
        if getattr(settings, name) not in choices
    ]
