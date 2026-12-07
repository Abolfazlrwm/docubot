from django.apps import AppConfig


class ApiKeysConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.apikeys"
    verbose_name = "API keys"

    def ready(self):
        # Registers the X-API-Key security scheme with drf-spectacular.
        from apps.apikeys import schema  # noqa: F401
