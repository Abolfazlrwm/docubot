from django.apps import AppConfig
from django.core.checks import register

from apps.chat.checks import check_choices


class ChatConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.chat"

    def ready(self):
        register(check_choices)
