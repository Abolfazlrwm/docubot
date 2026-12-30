"""Run in the disposable Compose web container, with a separate worker and Beat."""

import os
import time
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from celery.exceptions import OperationalError
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.documents.models import Document
from apps.documents.tasks import process_document_task


def upload(client, filename):
    response = client.post(
        reverse("documents:document-list"),
        {"file": SimpleUploadedFile(filename, b"Return the bicycle by noon.")},
        format="multipart",
    )
    assert response.status_code == 201, response.status_code
    return response.data["id"]


def check_searchable(client, document_id):
    deadline = time.monotonic() + 100
    while time.monotonic() < deadline:
        document = Document.objects.get(pk=document_id)
        if document.status == Document.Status.READY:
            break
        assert document.status != Document.Status.FAILED, f"Processing failed for {document_id}"
        time.sleep(1)
    else:
        raise AssertionError(f"Document {document_id} did not become ready")

    response = client.post(
        reverse("chat:search"),
        {"query": "bicycle", "mode": "keyword", "document_ids": [document_id]},
        format="json",
    )
    assert response.status_code == 200, response.status_code
    assert [(hit["document_id"], hit["page"]) for hit in response.data] == [(document_id, 1)]


def check_worker():
    assert os.environ.get("DOCUBOT_SMOKE_TEST") == "1", "Use the disposable CI stack"
    assert settings.EMBEDDING_PROVIDER == "fake"
    assert not settings.CELERY_TASK_ALWAYS_EAGER
    username = f"ci-{uuid4().hex}"
    user = get_user_model().objects.create_user(username=username, email=f"{username}@example.org")
    client = APIClient(HTTP_HOST="localhost")
    client.force_authenticate(user)
    check_searchable(client, upload(client, "regular.txt"))

    with patch.object(process_document_task, "delay", side_effect=OperationalError("offline")):
        missed = upload(client, "missed.txt")
    # Age only this row. Beat and the worker must discover and process it themselves.
    stale = timezone.now() - timedelta(seconds=settings.PROCESSING_STALE_AFTER_SECONDS + 1)
    changed = Document.objects.filter(pk=missed, status=Document.Status.PENDING).update(
        updated_at=stale
    )
    assert changed == 1
    check_searchable(client, missed)


check_worker()
