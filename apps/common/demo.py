from django.conf import settings
from django.views.generic import TemplateView

from apps.documents.validators import ALLOWED_EXTENSIONS

DEMO_CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' data:",
        "font-src 'self'",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ]
)
DEMO_PERMISSIONS_POLICY = "camera=(), microphone=(), geolocation=(), payment=()"


class DemoView(TemplateView):
    template_name = "demo.html"

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            upload_extensions=",".join(sorted(ALLOWED_EXTENSIONS)),
            upload_limit=settings.MAX_UPLOAD_SIZE,
            query_limit=settings.QUERY_MAX_LENGTH,
            **kwargs,
        )

    def get(self, request, *args, **kwargs):
        response = super().get(request, *args, **kwargs)
        response["Content-Security-Policy"] = DEMO_CONTENT_SECURITY_POLICY
        response["Permissions-Policy"] = DEMO_PERMISSIONS_POLICY
        return response
