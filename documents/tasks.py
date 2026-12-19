import logging
from celery import shared_task
from django.db import transaction
from .models import Document
from .services import (
    extract_and_save_pages,
    create_document_chunks,
)
from google.genai import errors as genai_errors

logger = logging.getLogger(__name__)


@shared_task(
    bind=True,
    max_retries=3,
    default_retry_delay=10,
)
def process_document(self, document_id):
    try:
        document = Document.objects.get(id=document_id)

        document.processing_status = "PROCESSING"
        document.save(update_fields=["processing_status"])

        extract_and_save_pages(document)
        create_document_chunks(document)

        with transaction.atomic():

            Document.objects.filter(
                document_group=document.document_group
            ).exclude(
                id=document.id
            ).update(is_current=False)

            Document.objects.filter(
                id=document.id
            ).update(
                processing_status="COMPLETED",
                is_current=True
            )

        return {"document_id": document_id, "status": "COMPLETED"}
    except Document.DoesNotExist:
        logger.error(
            "Document with ID %s does not exist.",
            document_id
        )
        return {
            "document_id": document_id,
            "status": "NOT_FOUND"
        }

    except genai_errors.APIError as error:

        # Retry temporary server errors and rate limits
        if error.code is not None and (
            error.code == 429 or error.code >= 500
        ):

            if self.request.retries < self.max_retries:
                logger.warning(
                    "Temporary Gemini API error for document %s. "
                    "Retrying: %s",
                    document_id,
                    error
                )
                raise self.retry(exc=error)

        logger.exception(
            "Permanent Gemini API error for document %s",
            document_id
        )

        Document.objects.filter(id=document_id).update(
            processing_status="FAILED"
        )
        raise

    except Exception:
        # Other permanent errors, such as invalid PDFs or programming errors
        logger.exception(
            "Document processing failed for ID %s",
            document_id
        )

        Document.objects.filter(id=document_id).update(
            processing_status="FAILED"
        )
        raise