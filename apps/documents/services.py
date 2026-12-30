import logging
from datetime import timedelta
from functools import partial

from celery.exceptions import OperationalError
from django.conf import settings
from django.core.files.base import File
from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils import timezone
from redis.exceptions import RedisError

from apps.common.ai.embeddings import embed_texts, get_embedding_provider
from apps.common.exceptions import PermanentProcessingError, TransientProcessingError
from apps.documents.chunking import chunk_text
from apps.documents.extraction import extract_pages
from apps.documents.models import Chunk, Document
from apps.documents.validators import strip_unsafe_basename, validate_document_file

logger = logging.getLogger(__name__)
ERROR_MESSAGE_MAX_LENGTH = 1000
TITLE_MAX_LENGTH = 255


def create_document(*, owner, uploaded_file: File, title: str | None = None) -> Document:
    validate_document_file(uploaded_file, max_size=settings.MAX_UPLOAD_SIZE)
    original_filename = strip_unsafe_basename(uploaded_file.name)
    document = Document.objects.create(
        owner=owner,
        title=(title or original_filename)[:TITLE_MAX_LENGTH],
        file=uploaded_file,
        original_filename=original_filename[:TITLE_MAX_LENGTH],
        content_type=getattr(uploaded_file, "content_type", "") or "",
        size_bytes=uploaded_file.size,
    )
    transaction.on_commit(partial(enqueue_processing, document.pk))
    return document


def delete_document(document: Document) -> None:
    # A rollback must leave the file readable by the surviving row.
    file_name = document.file.name
    with transaction.atomic():
        document.delete()
        transaction.on_commit(partial(default_storage.delete, file_name))


def enqueue_processing(document_id: int) -> bool:
    from apps.documents.tasks import process_document_task

    try:
        process_document_task.delay(document_id)
    except (OperationalError, RedisError, ConnectionError, TimeoutError):
        # The row is committed. Returning a failed upload would invite a duplicate.
        logger.warning(
            "Document %s is pending after a queue failure; recovery will retry", document_id
        )
        return False
    return True


def _expired_claims(cutoff) -> Q:
    return Q(status=Document.Status.PROCESSING) & (
        Q(processing_started_at__lt=cutoff) | Q(processing_started_at__isnull=True)
    )


def requeue_stalled_documents(*, batch_size: int = 100) -> int:
    """Reserve a batch for redelivery, including missed publishes and dead workers."""
    now = timezone.now()
    cutoff = now - timedelta(seconds=settings.PROCESSING_STALE_AFTER_SECONDS)
    pending = Q(status=Document.Status.PENDING, updated_at__lt=cutoff)
    with transaction.atomic():
        ids = list(
            Document.objects.select_for_update(skip_locked=True)
            .filter(pending | _expired_claims(cutoff))
            .order_by("updated_at", "pk")
            .values_list("pk", flat=True)[:batch_size]
        )
        if not ids:
            return 0
        Document.objects.filter(pk__in=ids).update(
            status=Document.Status.PENDING, processing_started_at=None, updated_at=now
        )
        for document_id in ids:
            transaction.on_commit(partial(enqueue_processing, document_id))
    return len(ids)


def process_document(document_id: int, *, final_attempt: bool = False) -> None:
    document = _claim_document(document_id)
    if document is None:
        return
    try:
        _run_processing_pipeline(document)
    except PermanentProcessingError as exc:
        _fail_claim(document, str(exc) or "Processing failed.")
    except TransientProcessingError as exc:
        if final_attempt:
            _fail_claim(document, f"Processing failed after exhausting retries: {exc}")
        else:
            _current_claim(document).update(
                status=Document.Status.PENDING,
                processing_started_at=None,
                updated_at=timezone.now(),
            )
        raise
    except Exception:
        _fail_claim(document, "Document processing failed.")
        raise


def _claim_document(document_id: int) -> Document | None:
    cutoff = timezone.now() - timedelta(seconds=settings.PROCESSING_STALE_AFTER_SECONDS)
    available = Q(status=Document.Status.PENDING)
    with transaction.atomic():
        document = (
            Document.objects.select_for_update()
            .filter(available | _expired_claims(cutoff), pk=document_id)
            .first()
        )
        if document is None:
            return None
        document.status = Document.Status.PROCESSING
        document.processing_started_at = timezone.now()
        document.save(update_fields=["status", "processing_started_at", "updated_at"])
    return document


def _current_claim(document: Document) -> QuerySet[Document]:
    # An older worker may finish after its claim has been reassigned.
    return Document.objects.filter(
        pk=document.pk,
        status=Document.Status.PROCESSING,
        processing_started_at=document.processing_started_at,
    )


def _fail_claim(document: Document, message: str) -> None:
    _current_claim(document).update(
        status=Document.Status.FAILED,
        error_message=message[:ERROR_MESSAGE_MAX_LENGTH],
        processing_started_at=None,
        updated_at=timezone.now(),
    )


def reprocess_document(document: Document) -> bool:
    changed = Document.objects.filter(pk=document.pk, status=Document.Status.FAILED).update(
        status=Document.Status.PENDING,
        error_message="",
        processing_started_at=None,
        updated_at=timezone.now(),
    )
    if changed:
        transaction.on_commit(partial(enqueue_processing, document.pk))
    return bool(changed)


def _run_processing_pipeline(document: Document) -> None:
    pages = extract_pages(document)
    # Never merge across a page boundary: citations use the original PDF page.
    located = [
        (page_number, chunk) for page_number, page_text in pages for chunk in chunk_text(page_text)
    ]
    if not located:
        raise PermanentProcessingError("No extractable text found, scanned PDFs are not supported.")
    vectors = embed_texts(get_embedding_provider(), [content for _, content in located])
    with transaction.atomic():
        if not _current_claim(document).select_for_update().exists():
            return
        document.chunks.all().delete()
        Chunk.objects.bulk_create(
            Chunk(
                document=document,
                chunk_index=index,
                page=page_number,
                content=content,
                embedding=vector,
            )
            for index, ((page_number, content), vector) in enumerate(
                zip(located, vectors, strict=True)
            )
        )
        document.status = Document.Status.READY
        document.error_message = ""
        document.processing_started_at = None
        document.save(
            update_fields=["status", "error_message", "processing_started_at", "updated_at"]
        )
