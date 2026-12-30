import io
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from rest_framework import status

from apps.common.exceptions import PermanentProcessingError
from apps.documents import docx
from apps.documents.models import Document
from apps.documents.validators import validate_document_file

WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
STRICT = "http://purl.oclc.org/ooxml/wordprocessingml/main"
DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"


def word_file(body, *, ns=WORD, main_type=DOCX_TYPE, prolog="", extra=None):
    metadata = (
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        f'<Override PartName="/word/document.xml" ContentType="{main_type}"/>'
        "</Types>"
    )
    buffer = io.BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", metadata)
        if body is not None:
            archive.writestr(
                "word/document.xml",
                f'{prolog}<w:document xmlns:w="{ns}"><w:body>{body}</w:body></w:document>',
            )
        for path, data in (extra or {}).items():
            archive.writestr(path, data)
    return buffer.getvalue()


def upload(api, name, data):
    file = SimpleUploadedFile(name, data, content_type="application/octet-stream")
    return api.post(reverse("documents:document-list"), {"file": file}, format="multipart")


def search(api, query):
    response = api.post(reverse("chat:search"), {"query": query, "mode": "keyword"})
    assert response.status_code == status.HTTP_200_OK
    return response.data


@pytest.mark.parametrize("ns", [WORD, STRICT])
def test_word_runs_tables_and_blank_pages_survive_indexing(
    auth_api, django_capture_on_commit_callbacks, ns
):
    data = word_file(
        "<w:p><w:r><w:t>Field</w:t></w:r><w:r><w:t>work</w:t><w:tab/>"
        "<w:t>notes</w:t><w:br/><w:t>دفتر سفر</w:t></w:r></w:p>"
        '<w:p><w:r><w:br w:type="page"/><w:br w:type="page"/></w:r></w:p>'
        "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>قطار</w:t></w:r></w:p></w:tc>"
        "<w:tc><w:p><w:r><w:t>TR14</w:t></w:r></w:p></w:tc></w:tr></w:tbl>",
        ns=ns,
        extra={"word/header1.xml": "not part of the body"},
    )
    with django_capture_on_commit_callbacks(execute=True):
        response = upload(auth_api, "notes.DOCX", data)
    assert response.status_code == status.HTTP_201_CREATED
    document = Document.objects.get(pk=response.data["id"])
    assert document.status == Document.Status.READY
    with document.file.open("rb") as stored:
        assert stored.read() == data
    assert list(document.chunks.values_list("page", "content")) == [
        (1, "Fieldwork notes\nدفتر سفر"),
        (3, "قطار\nTR14"),
    ]
    (hit,) = search(auth_api, "TR14")
    assert (hit["document_id"], hit["page"]) == (document.pk, 3)


def test_paragraph_breaks_not_cached_print_layout_determine_word_pages():
    data = word_file(
        "<w:p><w:r><w:t>First</w:t><w:lastRenderedPageBreak/><w:cr/><w:t>line</w:t></w:r></w:p>"
        '<w:p><w:pPr><w:pageBreakBefore w:val="0"/></w:pPr><w:r><w:t>Same page</w:t></w:r></w:p>'
        "<w:p><w:pPr><w:pageBreakBefore/></w:pPr><w:r><w:t>Next</w:t></w:r></w:p>"
    )
    pages = docx.read_docx(io.BytesIO(data), max_size=4096)
    assert [text.strip() for text in pages] == ["First\nline\nSame page", "Next"]


@pytest.mark.parametrize("suffix", ["md", "MARKDOWN"])
def test_markdown_is_searchable_as_source(auth_api, django_capture_on_commit_callbacks, suffix):
    source = "# راهنما\n\nSee [orders](./orders) for `TR14`."
    with django_capture_on_commit_callbacks(execute=True):
        response = upload(auth_api, f"readme.{suffix}", source.encode("utf-8-sig"))
    assert response.status_code == status.HTTP_201_CREATED
    (hit,) = search(auth_api, "TR14")
    assert hit["document_id"] == response.data["id"]
    assert hit["page"] == 1
    assert hit["content"] == source


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("text.md", b"\xff\xfe"),
        ("not-word.docx", b"plain text"),
        ("missing.docx", word_file(None)),
        ("wrong.docx", word_file("", main_type="text/plain")),
        ("macro.docx", word_file("", extra={"word/vbaProject.bin": b""})),
    ],
)
def test_invalid_upload_does_not_create_a_document(auth_api, name, data):
    response = upload(auth_api, name, data)
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "file" in response.data
    assert not Document.objects.exists()


def test_expanded_body_limit_applies_on_upload_and_reprocessing():
    data = word_file("<w:p><w:r><w:t>" + "a" * 4096 + "</w:t></w:r></w:p>")
    file = SimpleUploadedFile("notes.docx", data)
    with pytest.raises(ValidationError, match="expanded DOCX"):
        validate_document_file(file, max_size=len(data))
    assert file.tell() == 0
    with pytest.raises(PermanentProcessingError, match="expanded DOCX"):
        docx.read_docx(file, max_size=len(data))


@pytest.mark.parametrize(
    ("data", "error"),
    [
        (word_file("<w:p>"), "unreadable"),
        (word_file("", ns="urn:unrelated"), "no document body"),
        (word_file("<w:p/>", prolog="<!DOCTYPE w:document>"), "document type"),
        (word_file("<w:p/>"), "no readable text"),
    ],
)
def test_unreadable_word_body_fails_without_chunks(
    auth_api, django_capture_on_commit_callbacks, data, error
):
    with django_capture_on_commit_callbacks(execute=True):
        response = upload(auth_api, "broken.docx", data)
    assert response.status_code == status.HTTP_201_CREATED
    document = Document.objects.get(pk=response.data["id"])
    assert document.status == Document.Status.FAILED
    assert error in document.error_message
    assert not document.chunks.exists()


@pytest.mark.parametrize("limit", ["MAX_ELEMENTS", "MAX_DEPTH"])
def test_word_structure_limits_are_enforced(monkeypatch, limit):
    monkeypatch.setattr(docx, limit, 3)
    data = word_file("<w:p><w:r><w:t>Room</w:t></w:r></w:p>")
    with pytest.raises(PermanentProcessingError, match="too complex"):
        docx.read_docx(io.BytesIO(data), max_size=4096)
