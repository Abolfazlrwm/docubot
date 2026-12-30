"""The demo page ships a strict CSP, and its markup/JS must stay compatible with it."""

from html import unescape
from html.parser import HTMLParser
from pathlib import Path

import pytest
from django.conf import settings
from django.urls import reverse
from rest_framework import status

from apps.common.demo import DEMO_CONTENT_SECURITY_POLICY
from apps.documents.validators import ALLOWED_EXTENSIONS

pytestmark = pytest.mark.django_db

SCRIPT = Path(settings.BASE_DIR, "static", "demo", "app.js")


@pytest.mark.parametrize("url_name", ["demo", "home"])
def test_demo_page_sends_security_headers(client, url_name):
    response = client.get(reverse(url_name))

    assert response.status_code == status.HTTP_200_OK
    assert response["Content-Security-Policy"] == DEMO_CONTENT_SECURITY_POLICY
    assert "script-src 'self'" in response["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in response["Content-Security-Policy"]
    assert "camera=()" in response["Permissions-Policy"]


def test_demo_uses_the_upload_and_query_limits(client, settings):
    settings.MAX_UPLOAD_SIZE = 512
    settings.QUERY_MAX_LENGTH = 450
    html = client.get(reverse("demo")).content.decode()
    assert f'accept="{",".join(sorted(ALLOWED_EXTENSIONS))}"' in html
    assert "512 bytes per file" in " ".join(unescape(html).split())
    assert 'maxlength="450"' in html


class InlineCodeFinder(HTMLParser):
    """Collect everything a strict CSP would block. A real parser, not a regex:
    tag and attribute names are case-insensitive (<SCRIPT>, onClick=...)."""

    def __init__(self):
        super().__init__()
        self.violations: list[str] = []

    def handle_starttag(self, tag, attrs):
        names = {name for name, _ in attrs}  # HTMLParser lowercases names
        if tag == "script" and "src" not in names:
            self.violations.append("inline <script>")
        if tag == "style":
            self.violations.append("<style> element")
        if "style" in names:
            self.violations.append(f"style attribute on <{tag}>")
        self.violations += [f"{name} handler on <{tag}>" for name in names if name.startswith("on")]


def find_inline_code(html: str) -> list[str]:
    finder = InlineCodeFinder()
    finder.feed(html)
    return finder.violations


def test_template_has_no_inline_scripts_or_styles():
    """'script-src/style-src self' would silently break inline code."""
    from django.template.loader import render_to_string

    assert find_inline_code(render_to_string("demo.html")) == []


@pytest.mark.parametrize(
    "html",
    [
        "<SCRIPT>alert(1)</SCRIPT>",
        "<script type=module>x()</script>",
        "<div STYLE='color:red'></div>",
        "<button onClick='x()'></button>",
        "<style>p{}</style>",
    ],
)
def test_inline_code_finder_catches_every_variant(html):
    assert find_inline_code(html)


def test_inline_code_finder_allows_external_scripts():
    assert find_inline_code('<script src="/static/demo/app.js"></script>') == []


def test_script_injects_no_inline_style_attributes():
    """innerHTML with style="..." is blocked by style-src 'self'."""
    assert 'style="' not in SCRIPT.read_text(encoding="utf-8")


def test_demo_script_uses_the_v15_endpoints():
    script = SCRIPT.read_text(encoding="utf-8")

    assert "/auth/logout/" in script  # server-side session revocation on sign-out
    assert "/export/?as=markdown" in script
    assert ".slice().reverse()" not in script  # history renders oldest-first
