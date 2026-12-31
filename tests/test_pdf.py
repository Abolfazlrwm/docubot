"""A Persian PDF reads like its source, whichever tool made it.

Each tool typeset files/persian/source.txt, and Chrome also layout.txt. The PDF files differ in
how they store letters, numbers and spaces.
"""

import subprocess
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.chat.retrieval import keyword_search
from apps.common.exceptions import PermanentProcessingError
from apps.documents.extraction import extract_pages, normalize_text
from apps.documents.pdf import read_pages
from apps.documents.services import process_document
from apps.documents.spelling import fold_spelling
from tests.factories import DocumentFactory
from tests.pdf import build_pdf

FILES = Path(__file__).parent / "files"
SOURCE = (FILES / "persian" / "source.txt").read_text(encoding="utf-8").strip()
LAYOUT = (FILES / "persian" / "layout.txt").read_text(encoding="utf-8").strip()


def read(tool: str) -> str:
    [page] = read_pages((FILES / "persian" / f"{tool}.pdf").read_bytes())
    return normalize_text(page)


def make_document(owner, data: bytes):
    return DocumentFactory(
        owner=owner,
        original_filename="rules.pdf",
        file=SimpleUploadedFile("rules.pdf", data, content_type="application/pdf"),
    )


@pytest.mark.parametrize("tool", ["chrome", "libreoffice", "macos", "typst", "weasyprint", "word"])
def test_text_is_the_same_as_the_source(tool):
    assert read(tool) == SOURCE


def test_latex_gaps_become_spaces():
    """XeLaTeX stores no spaces and leaves a gap for the zero-width joiner."""
    lines = fold_spelling(read("xelatex")).splitlines()
    assert lines[:6] == fold_spelling(SOURCE).splitlines()[:6]


def test_table_ranges_latin_names_and_turned_text():
    assert read("layout") == LAYOUT


@pytest.mark.django_db
def test_words_of_a_persian_pdf_are_found(user):
    document = make_document(user, (FILES / "persian" / "chrome.pdf").read_bytes())
    process_document(document.pk)
    hits = keyword_search(user, "جریمهٔ دیرکرد کتاب\u200cهای امانی")
    assert [hit.document_id for hit in hits] == [document.pk]


def test_word_broken_at_the_end_of_a_line():
    assert read_pages(build_pdf("Take an infor-\nmation leaflet.")) == [
        "Take an information leaflet."
    ]


@pytest.mark.django_db
def test_encrypted_pdf_is_permanent(user):
    document = make_document(user, (FILES / "encrypted.pdf").read_bytes())
    with pytest.raises(PermanentProcessingError, match="encrypted"):
        extract_pages(document)


@pytest.mark.django_db
def test_crash_of_the_reader_fails_only_the_document(user, monkeypatch):
    crash = subprocess.CompletedProcess([], returncode=-11, stdout=b"")
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: crash)
    with pytest.raises(PermanentProcessingError, match="corrupt or unreadable"):
        extract_pages(make_document(user, build_pdf("Hello")))
