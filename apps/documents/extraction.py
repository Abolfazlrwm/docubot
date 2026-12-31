"""Text extraction from stored documents."""

import contextlib
import io
import json
import re
import subprocess
import sys
from pathlib import Path

from django.conf import settings

from apps.common.exceptions import PermanentProcessingError
from apps.documents.docx import read_docx
from apps.documents.letters import plain_letters

_SPACES = re.compile(r"[ \t\f\v]+")
_SPACES_AROUND_NEWLINES = re.compile(r" *\n *")
_CARRIAGE_RETURNS = re.compile(r"\r\n?")
_EXCESS_NEWLINES = re.compile(r"\n{3,}")


def normalize_text(text: str) -> str:
    """Use plain letters, collapse space runs, drop null bytes and \r, cap blank-line runs.

    Newlines are preserved (paragraph structure feeds the chunker) but runs of
    three or more collapse to a single blank line.
    """
    text = plain_letters(text).replace("\x00", "")
    text = _CARRIAGE_RETURNS.sub("\n", text)
    text = _SPACES.sub(" ", text)
    text = _SPACES_AROUND_NEWLINES.sub("\n", text)
    text = _EXCESS_NEWLINES.sub("\n\n", text)
    return text.strip()


def extract_text(document) -> str:
    """Return normalized whole-document text (pages joined with newlines)."""
    return "\n".join(text for _, text in extract_pages(document))


def extract_pages(document) -> list[tuple[int, str]]:
    """Number before dropping blanks so later citations keep their source page."""
    data = _read_file(document)
    extension = Path(document.original_filename).suffix.lower()
    if extension == ".pdf":
        raw_pages = _extract_pdf_pages(data)
    elif extension == ".docx":
        raw_pages = read_docx(io.BytesIO(data), max_size=settings.MAX_UPLOAD_SIZE)
    else:
        raw_pages = [_decode_utf8(data)]
    pages = []
    for number, raw in enumerate(raw_pages, start=1):
        text = normalize_text(raw)
        if text:
            pages.append((number, text))
    if not pages:
        if extension == ".pdf":
            raise PermanentProcessingError("No text found; scanned PDFs need OCR first.")
        raise PermanentProcessingError("The document contains no readable text.")
    return pages


def _extract_pdf_pages(data: bytes) -> list[str]:
    """Read the pages in a separate process.

    PDFium is native code and the file is untrusted. A crash or a decompression
    bomb must fail this document, not the worker.
    """
    reader = subprocess.run(
        [sys.executable, "-m", "apps.documents.pdf"],
        input=data,
        stdout=subprocess.PIPE,
        cwd=settings.BASE_DIR,
    )
    result = json.loads(reader.stdout) if reader.returncode == 0 else {}
    if "pages" not in result:
        raise PermanentProcessingError(result.get("error", "The PDF is corrupt or unreadable."))
    return result["pages"]


def _read_file(document) -> bytes:
    try:
        return document.file.read()
    except (OSError, ValueError) as exc:
        # OSError: storage failure; ValueError: the field has no file at all.
        raise PermanentProcessingError("The stored file could not be read.") from exc
    finally:
        with contextlib.suppress(OSError, ValueError):
            document.file.close()


def _decode_utf8(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise PermanentProcessingError("The file is not valid UTF-8 text.") from exc
