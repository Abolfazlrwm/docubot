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
