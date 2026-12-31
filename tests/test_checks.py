import re
import runpy

import pytest
from django.core.management import call_command
from django.core.management.base import SystemCheckError

from apps.chat.checks import CHOICES
from config.settings import base


@pytest.mark.parametrize("name", CHOICES)
def test_misspelled_choice_stops_startup(settings, name):
    setattr(settings, name, "hybird")
    with pytest.raises(SystemCheckError, match=f"{name} is 'hybird'. Use one of: "):
        call_command("check")


def test_blank_mode_means_the_default(monkeypatch):
    monkeypatch.setenv("SEARCH_MODE", "")
    monkeypatch.setenv("RETRIEVAL_MODE", "")
    configured = runpy.run_path(base.__file__)
    assert configured["SEARCH_MODE"] == configured["RETRIEVAL_MODE"] == "hybrid"


def test_example_file_shows_the_defaults(monkeypatch):
    example = (base.BASE_DIR / ".env.example").read_text(encoding="utf-8")
    shown = dict(re.findall(r"^# ([A-Z_]+)=(\S+)$", example, re.MULTILINE))
    for name in shown:
        monkeypatch.delenv(name, raising=False)
    defaults = runpy.run_path(base.__file__)
    assert shown == {name: str(defaults[name]) for name in shown}
