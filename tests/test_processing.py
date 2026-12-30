from io import StringIO

import pytest
from celery.exceptions import OperationalError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from apps.common.ai.embeddings import FakeEmbeddingProvider
from apps.common.exceptions import PermanentProcessingError, TransientProcessingError
from apps.documents.models import Chunk, Document
from apps.documents.services import (
    create_document,
    process_document,
    reprocess_document,
    requeue_stalled_documents,
)
from apps.documents.tasks import process_document_task, recover_documents
from tests.factories import DocumentFactory
from tests.pdf import build_multipage_pdf, build_pdf

pytestmark = pytest.mark.django_db

LIST_URL = reverse("documents:document-list")

LONG_TEXT = (
    "Library members may borrow a bicycle for three hours. "
    "Return the bicycle to the desk before closing time. "
) * 30


def detail_url(document_id):
    return reverse("documents:document-detail", args=[document_id])


def reprocess_url(document_id):
    return reverse("documents:document-reprocess", args=[document_id])


def make_document(owner, text=LONG_TEXT, name="doc.txt"):
    return DocumentFactory(
        owner=owner,
        file=SimpleUploadedFile(name, text.encode("utf-8"), content_type="text/plain"),
    )


class TestProcessDocumentService:
    def test_success_path(self, user):
        document = make_document(user)

        process_document(document.pk)

        document.refresh_from_db()
        assert document.status == Document.Status.READY
        assert document.error_message == ""
        chunks = list(document.chunks.order_by("chunk_index"))
        assert len(chunks) > 1
        assert [chunk.chunk_index for chunk in chunks] == list(range(len(chunks)))
        assert all(len(chunk.embedding) == 384 for chunk in chunks)
        assert all(chunk.content.strip() for chunk in chunks)

    def test_chunks_cite_real_pdf_page_numbers_after_blank_pages(self, user):
        """Regression: a blank first page used to shift every chunk's page by one."""
        pdf = build_multipage_pdf([None, "Cover letter text", None, "Pricing appendix text"])
        document = DocumentFactory(
            owner=user,
            original_filename="report.pdf",
            file=SimpleUploadedFile("report.pdf", pdf, content_type="application/pdf"),
        )

        process_document(document.pk)

        document.refresh_from_db()
        assert document.status == Document.Status.READY
        pages = {chunk.content: chunk.page for chunk in document.chunks.all()}
        assert pages == {"Cover letter text": 2, "Pricing appendix text": 4}

    def test_running_twice_never_duplicates_chunks(self, user):
        document = make_document(user)
        process_document(document.pk)
        first_count = document.chunks.count()

        process_document(document.pk)

        assert document.chunks.count() == first_count
        assert Chunk.objects.filter(document=document).count() == first_count

    def test_reprocessing_replaces_chunks(self, user, settings):
        document = make_document(user)
        process_document(document.pk)
        first_count = document.chunks.count()
        document.status = Document.Status.FAILED
        document.save(update_fields=["status"])
        assert reprocess_document(document)
        settings.CHUNK_SIZE = 100
        settings.CHUNK_OVERLAP = 20

        process_document(document.pk)

        second_count = document.chunks.count()
        assert second_count > first_count
        indexes = list(
            Chunk.objects.filter(document=document).values_list("chunk_index", flat=True)
        )
        assert len(indexes) == len(set(indexes))

    def test_skips_already_ready_document(self, user):
        document = make_document(user, text="tiny text")
        document.status = Document.Status.READY
        document.save(update_fields=["status"])

        process_document(document.pk)

        assert document.chunks.count() == 0  # no work was done
        document.refresh_from_db()
        assert document.status == Document.Status.READY

    def test_delayed_duplicate_does_not_restart_a_failed_document(self, user):
        document = DocumentFactory(
            owner=user, status=Document.Status.FAILED, error_message="failed"
        )
        process_document(document.pk)
        document.refresh_from_db()
        assert document.status == Document.Status.FAILED
        assert document.error_message == "failed"
        assert not document.chunks.exists()

    def test_skips_document_claimed_by_another_worker(self, user):
        document = make_document(user, text="tiny text")
        document.status = Document.Status.PROCESSING
        document.processing_started_at = timezone.now()
        document.save(update_fields=["status", "processing_started_at"])

        process_document(document.pk)

        assert document.chunks.count() == 0
        document.refresh_from_db()
        assert document.status == Document.Status.PROCESSING

    def test_reclaims_stale_processing_document(self, user, settings):
        document = make_document(user, text="recovered text " * 30)
        document.status = Document.Status.PROCESSING
        # Claimed longer ago than the stale threshold: its worker must have died.
        document.processing_started_at = timezone.now() - timezone.timedelta(
            seconds=settings.PROCESSING_STALE_AFTER_SECONDS + 10
        )
        document.save(update_fields=["status", "processing_started_at"])

        process_document(document.pk)

        document.refresh_from_db()
        assert document.status == Document.Status.READY
        assert document.chunks.count() > 0

    def test_processing_without_started_at_is_treated_as_stale(self, user):
        document = make_document(user, text="legacy claim text " * 30)
        document.status = Document.Status.PROCESSING
        document.processing_started_at = None
        document.save(update_fields=["status"])

        process_document(document.pk)

        document.refresh_from_db()
        assert document.status == Document.Status.READY

    def test_stale_threshold_defaults_to_time_limit_plus_slack(self):
        # Computed at settings import: CELERY_TASK_TIME_LIMIT (300, no env override) + 60.
        from django.conf import settings as django_settings

        assert django_settings.PROCESSING_STALE_AFTER_SECONDS == 360

    def test_missing_document_is_a_noop(self):
        process_document(999_999)  # must not raise

    def test_permanent_error_marks_failed_with_message(self, user):
        document = DocumentFactory(
            owner=user,
            file=SimpleUploadedFile("blank.pdf", build_pdf(None), content_type="application/pdf"),
        )

        process_document(document.pk)

        document.refresh_from_db()
        assert document.status == Document.Status.FAILED
        assert "scanned PDFs" in document.error_message
        assert len(document.error_message) <= 1000


class AlwaysTransientProvider(FakeEmbeddingProvider):
    def embed(self, texts):
        raise TransientProcessingError("network down")


class TestTaskRetries:
    def test_transient_error_releases_claim_and_reraises(self, user, monkeypatch):
        document = make_document(user)
        monkeypatch.setattr(
            "apps.documents.services.get_embedding_provider",
            lambda: AlwaysTransientProvider(dimensions=384),
        )

        with pytest.raises(TransientProcessingError):
            process_document(document.pk)

        # The claim must be released so the queued Celery retry can start over.
        document.refresh_from_db()
        assert document.status == Document.Status.PENDING

    def test_task_is_configured_for_exponential_backoff_retries(self):
        assert process_document_task.autoretry_for == (TransientProcessingError,)
        assert process_document_task.max_retries == 3
        assert process_document_task.retry_backoff
        assert process_document_task.retry_jitter

    def test_retries_exhausted_marks_failed(self, user, monkeypatch):
        document = make_document(user)
        monkeypatch.setattr(
            "apps.documents.services.get_embedding_provider", AlwaysTransientProvider
        )
        with pytest.raises(TransientProcessingError):
            process_document_task.apply(
                args=[document.pk], retries=process_document_task.max_retries, throw=True
            )

        document.refresh_from_db()
        assert document.status == Document.Status.FAILED
        assert document.processing_started_at is None
        assert "network down" in document.error_message


class TestScheduledRecovery:
    def test_upload_survives_failed_publish_and_another_missed_delivery(
        self, user, settings, monkeypatch, django_capture_on_commit_callbacks
    ):
        def unavailable(document_id):
            raise OperationalError("broker offline")

        cutoff = timezone.now() - timezone.timedelta(
            seconds=settings.PROCESSING_STALE_AFTER_SECONDS + 1
        )
        published = []
        with monkeypatch.context() as patch:
            patch.setattr(process_document_task, "delay", unavailable)
            with django_capture_on_commit_callbacks(execute=True):
                document = create_document(
                    owner=user, uploaded_file=SimpleUploadedFile("book.txt", b"Page one")
                )
            document.refresh_from_db()
            assert document.status == Document.Status.PENDING
            assert requeue_stalled_documents() == 0
            Document.objects.filter(pk=document.pk).update(updated_at=cutoff)
            with django_capture_on_commit_callbacks(execute=True):
                assert requeue_stalled_documents() == 1
            document.refresh_from_db()
            assert document.status == Document.Status.PENDING
            assert document.updated_at > cutoff

        Document.objects.filter(pk=document.pk).update(updated_at=cutoff)
        with monkeypatch.context() as patch:
            patch.setattr(process_document_task, "delay", published.append)
            with django_capture_on_commit_callbacks(execute=True):
                assert requeue_stalled_documents() == 1
                assert published == []
                assert requeue_stalled_documents() == 0
        assert published == [document.pk]

        Document.objects.filter(pk=document.pk).update(updated_at=cutoff)
        with django_capture_on_commit_callbacks(execute=True):
            recover_documents()
        document.refresh_from_db()
        assert document.status == Document.Status.READY
        assert document.chunks.get().content == "Page one"
        assert requeue_stalled_documents() == 0

    def test_recovery_runs_on_beat(self, settings):
        job = settings.CELERY_BEAT_SCHEDULE["recover-documents"]
        assert job["task"] == recover_documents.name
        assert 0 < job["schedule"] <= job["options"]["expires"]

    def test_recovery_reserves_only_abandoned_work_in_bounded_batches(
        self, user, settings, monkeypatch, django_capture_on_commit_callbacks
    ):
        now = timezone.now()
        stale = now - timezone.timedelta(seconds=settings.PROCESSING_STALE_AFTER_SECONDS + 1)
        abandoned = DocumentFactory(
            owner=user, status=Document.Status.PROCESSING, processing_started_at=stale
        )
        legacy = DocumentFactory(owner=user, status=Document.Status.PROCESSING)
        DocumentFactory(owner=user, status=Document.Status.PROCESSING, processing_started_at=now)
        DocumentFactory(owner=user, status=Document.Status.READY)
        DocumentFactory(owner=user, status=Document.Status.FAILED)
        Document.objects.filter(owner=user).update(updated_at=stale)
        published = []
        monkeypatch.setattr(process_document_task, "delay", published.append)

        with django_capture_on_commit_callbacks(execute=True):
            assert requeue_stalled_documents(batch_size=1) == 1
            assert requeue_stalled_documents() == 1
            assert requeue_stalled_documents() == 0
        assert published == [abandoned.pk, legacy.pk]
        abandoned.refresh_from_db()
        assert abandoned.status == Document.Status.PENDING
        assert abandoned.processing_started_at is None

    @pytest.mark.parametrize("error", [None, PermanentProcessingError, TransientProcessingError])
    def test_expired_worker_cannot_finish_or_release_a_newer_claim(self, user, monkeypatch, error):
        document = make_document(user, text="obsolete result")
        newer = timezone.now() + timezone.timedelta(seconds=5)

        def finish_late(provider, texts):
            Document.objects.filter(pk=document.pk).update(processing_started_at=newer)
            if error:
                raise error("old worker")
            return provider.embed(texts)

        monkeypatch.setattr("apps.documents.services.embed_texts", finish_late)
        if error is TransientProcessingError:
            with pytest.raises(TransientProcessingError):
                process_document(document.pk)
        else:
            process_document(document.pk)
        document.refresh_from_db()
        assert document.status == Document.Status.PROCESSING
        assert document.processing_started_at == newer
        assert document.error_message == ""
        assert not document.chunks.exists()

    def test_only_one_retry_of_a_failed_row_wins(self, user):
        document = DocumentFactory(owner=user, status=Document.Status.FAILED)
        assert reprocess_document(document)
        assert not reprocess_document(document)

    def test_reembedding_reports_deferred_publishes(self, user, monkeypatch):
        first = DocumentFactory(owner=user, status=Document.Status.READY)
        second = DocumentFactory(owner=user, status=Document.Status.READY)
        published = []

        def publish(pk):
            if pk == first.pk:
                raise OperationalError("broker offline")
            published.append(pk)

        monkeypatch.setattr(process_document_task, "delay", publish)
        output = StringIO()
        call_command("reembed_documents", stdout=output)
        assert published == [second.pk]
        first.refresh_from_db()
        assert first.status == Document.Status.PENDING
        assert "Queued 1 document(s); 1 pending recovery" in output.getvalue()


class TestProcessingAPI:
    def test_upload_processes_to_ready_eagerly(
        self, auth_api, user, django_capture_on_commit_callbacks
    ):
        text = "این یک متن فارسی برای آزمون است. " * 40 + "Some English tail text."
        payload = {
            "file": SimpleUploadedFile("mixed.txt", text.encode("utf-8"), content_type="text/plain")
        }
        with django_capture_on_commit_callbacks(execute=True):
            response = auth_api.post(LIST_URL, payload, format="multipart")

        assert response.status_code == status.HTTP_201_CREATED
        assert response.data["chunk_count"] == 0  # nothing processed yet at create time

        detail = auth_api.get(detail_url(response.data["id"]))
        assert detail.data["status"] == Document.Status.READY
        assert detail.data["chunk_count"] > 0

    def test_reprocess_rejects_non_failed_document(self, auth_api, user):
        document = DocumentFactory(owner=user, status=Document.Status.READY)

        response = auth_api.post(reprocess_url(document.pk))

        assert response.status_code == status.HTTP_409_CONFLICT

    def test_reprocess_failed_document(self, auth_api, user, django_capture_on_commit_callbacks):
        document = make_document(user, text="recoverable text " * 30)
        document.status = Document.Status.FAILED
        document.error_message = "old failure"
        document.save(update_fields=["status", "error_message"])

        with django_capture_on_commit_callbacks(execute=True):
            response = auth_api.post(reprocess_url(document.pk))

        assert response.status_code == status.HTTP_200_OK
        document.refresh_from_db()
        assert document.status == Document.Status.READY
        assert document.error_message == ""
        assert document.chunks.count() > 0

    def test_reprocess_other_users_document_404(self, auth_api):
        document = DocumentFactory(status=Document.Status.FAILED)

        response = auth_api.post(reprocess_url(document.pk))

        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_reprocess_requires_authentication(self, api, user):
        document = DocumentFactory(owner=user, status=Document.Status.FAILED)

        response = api.post(reprocess_url(document.pk))

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_upload_of_unprocessable_pdf_ends_failed(
        self, auth_api, django_capture_on_commit_callbacks
    ):
        payload = {
            "file": SimpleUploadedFile("blank.pdf", build_pdf(None), content_type="application/pdf")
        }
        with django_capture_on_commit_callbacks(execute=True):
            response = auth_api.post(LIST_URL, payload, format="multipart")

        assert response.status_code == status.HTTP_201_CREATED
        detail = auth_api.get(detail_url(response.data["id"]))
        assert detail.data["status"] == Document.Status.FAILED
        assert "scanned PDFs" in detail.data["error_message"]
