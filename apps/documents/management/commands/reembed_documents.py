"""Re-embed all ready documents with the currently configured embedding provider.

Run after changing EMBEDDING_PROVIDER, EMBEDDING_MODEL, or any embedding input
convention (e.g. query/passage prefixes): old vectors are inconsistent with
new ones until every document is reprocessed.
"""

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.documents.models import Document
from apps.documents.services import enqueue_processing


class Command(BaseCommand):
    help = (
        "Reset every ready document to pending and re-queue processing, so all "
        "chunks are re-created with the currently configured embedding provider."
    )

    def handle(self, *args, **options):
        # Exclude all old embeddings from retrieval before publishing new work.
        with transaction.atomic():
            ids = list(
                Document.objects.select_for_update()
                .filter(status=Document.Status.READY)
                .order_by("pk")
                .values_list("pk", flat=True)
            )
            Document.objects.filter(pk__in=ids).update(
                status=Document.Status.PENDING,
                error_message="",
                processing_started_at=None,
                updated_at=timezone.now(),
            )
        queued = sum(enqueue_processing(document_id) for document_id in ids)
        self.stdout.write(f"Queued {queued} document(s); {len(ids) - queued} pending recovery.")
