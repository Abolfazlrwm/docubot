"""The zero-build demo UI page, served with a strict Content-Security-Policy.

The demo keeps its JWTs in localStorage (see SECURITY.md), so script injection
would be token theft. Everything the page needs is same-origin and external:
no inline scripts, no inline styles, no third-party hosts. The policy below
forbids anything else, which turns a future XSS bug into a blocked request.
The favicon is a data: URI, hence ``img-src data:``.
"""

from django.views.generic import TemplateView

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

    def get(self, request, *args, **kwargs):
        response = super().get(request, *args, **kwargs)
        response["Content-Security-Policy"] = DEMO_CONTENT_SECURITY_POLICY
        response["Permissions-Policy"] = DEMO_PERMISSIONS_POLICY
        return response
