"""The release workflow publishes CHANGELOG sections; keep the extractor honest."""

import pytest

from scripts.extract_release_notes import CHANGELOG, extract, main

SAMPLE = """# Changelog

## [Unreleased]

## [1.5.0] — 2026-12-06

### Fixed

- page numbers

## [1.4.1] — 2026-12-04

- older
"""


def test_extracts_the_tagged_section_only():
    assert extract(SAMPLE, "v1.5.0") == "### Fixed\n\n- page numbers\n"


def test_tag_prefix_is_optional_and_last_section_works():
    assert extract(SAMPLE, "1.4.1") == "- older\n"


def test_repository_links_point_at_the_tag():
    changelog = "## [2.0.0] — 2027-01-01\n\n[Steps](docs/A.md#b), [site](https://example.com/c)."
    assert extract(changelog, "v2.0.0") == (
        "[Steps](https://github.com/Abolfazlrwm/docubot/blob/v2.0.0/docs/A.md#b), "
        "[site](https://example.com/c).\n"
    )


@pytest.mark.parametrize("tag", ["v9.9.9", "Unreleased"])
def test_missing_or_empty_sections_fail(tag):
    with pytest.raises(LookupError):
        extract(SAMPLE, tag)


def test_current_release_has_notes():
    """The version in the OpenAPI settings must have a CHANGELOG section."""
    from django.conf import settings

    version = settings.SPECTACULAR_SETTINGS["VERSION"]

    assert extract(CHANGELOG.read_text(encoding="utf-8"), version).strip()


def test_cli_exit_codes(capsys):
    assert main(["x"]) == 2
    assert main(["x", "v0.0.0-nope"]) == 1
    assert "no (non-empty) section" in capsys.readouterr().err
