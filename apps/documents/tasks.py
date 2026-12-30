from apps.common.exceptions import TransientProcessingError
from apps.documents.services import process_document, requeue_stalled_documents
from config.celery import app as celery_app


@celery_app.task(
    bind=True,
    autoretry_for=(TransientProcessingError,),
    retry_backoff=True,
    retry_backoff_max=600,
    retry_jitter=True,
    max_retries=3,
)
def process_document_task(self, document_id: int) -> None:
    process_document(document_id, final_attempt=self.request.retries >= self.max_retries)


@celery_app.task(ignore_result=True)
def recover_documents() -> None:
    requeue_stalled_documents()
