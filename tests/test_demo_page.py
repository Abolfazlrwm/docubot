"""The demo page ships a strict CSP, and its markup/JS must stay compatible with it."""

import re
from pathlib import Path

import pytest
from django.conf import settings
from django.urls import reverse
from rest_framework import status

from apps.common.demo import DEMO_CONTENT_SECURITY_POLICY

pytestmark = pytest.mark.django_db

TEMPLATE = Path(settings.BASE_DIR, "templates", "demo.html")
SCRIPT = Path(settings.BASE_DIR, "static", "demo", "app.js")


@pytest.mark.parametrize("url_name", ["demo", "home"])
def test_demo_page_sends_security_headers(client, url_name):
    response = client.get(reverse(url_name))

    assert response.status_code == status.HTTP_200_OK
    assert response["Content-Security-Policy"] == DEMO_CONTENT_SECURITY_POLICY
    assert "script-src 'self'" in response["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in response["Content-Security-Policy"]
    assert "camera=()" in response["Permissions-Policy"]


def test_template_has_no_inline_scripts_or_styles():
    """'script-src/style-src self' would silently break inline code."""
    html = TEMPLATE.read_text(encoding="utf-8")

    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), "inline <script> found"
    assert "<style" not in html
    assert not re.search(r"\sstyle=", html), "inline style attribute found"
    assert not re.search(r"\son[a-z]+=", html), "inline event handler found"


def test_script_injects_no_inline_style_attributes():
    """innerHTML with style="..." is blocked by style-src 'self'."""
    assert 'style="' not in SCRIPT.read_text(encoding="utf-8")


def test_demo_script_uses_the_v15_endpoints():
    script = SCRIPT.read_text(encoding="utf-8")

    assert "/auth/logout/" in script  # server-side session revocation on sign-out
    assert "/export/?as=markdown" in script
    assert ".slice().reverse()" not in script  # history renders oldest-first
