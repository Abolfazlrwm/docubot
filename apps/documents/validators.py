import os
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import File

from apps.common.exceptions import PermanentProcessingError
from apps.documents.docx import read_docx

ALLOWED_EXTENSIONS = {".docx", ".markdown", ".md", ".pdf", ".txt"}
_PDF_MAGIC = b"%PDF-"


def _human_size(num_bytes: int) -> str:
    if num_bytes >= 1024 * 1024:
        return f"{num_bytes / (1024 * 1024):.0f} MB"
    if num_bytes >= 1024:
        return f"{num_bytes / 1024:.0f} KB"
    return f"{num_bytes} bytes"


def validate_extension(uploaded_file: File) -> str:
    extension = Path(uploaded_file.name).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise ValidationError(
            f"Unsupported file extension '{extension or 'none'}'. "
            f"Allowed extensions: {', '.join(sorted(ALLOWED_EXTENSIONS))}."
        )
    return extension


def validate_size(uploaded_file: File, max_size: int) -> None:
    if uploaded_file.size > max_size:
        raise ValidationError(
            f"File is too large ({_human_size(uploaded_file.size)}). "
            f"Maximum allowed size is {_human_size(max_size)}."
        )


def validate_document_file(uploaded_file: File, max_size: int | None = None) -> None:
    max_size = max_size if max_size is not None else settings.MAX_UPLOAD_SIZE
    extension = validate_extension(uploaded_file)
    validate_size(uploaded_file, max_size)
    uploaded_file.seek(0)
    try:
        if extension == ".pdf":
            if uploaded_file.read(len(_PDF_MAGIC)) != _PDF_MAGIC:
                raise ValidationError("This file is missing the PDF header.")
        elif extension == ".docx":
            read_docx(uploaded_file, max_size=max_size, metadata_only=True)
        else:
            uploaded_file.read().decode("utf-8")
    except UnicodeDecodeError:
        raise ValidationError("Save the file as UTF-8 text.") from None
    except PermanentProcessingError as exc:
        raise ValidationError(str(exc)) from exc
    finally:
        uploaded_file.seek(0)


def strip_unsafe_basename(filename: str) -> str:
    basename = os.path.basename(filename.replace("\\", "/")).strip(" .")
    return basename[:255]
