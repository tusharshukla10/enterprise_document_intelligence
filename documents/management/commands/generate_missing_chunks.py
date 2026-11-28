
from django.core.management.base import BaseCommand
from documents.models import Document, DocumentPage, DocumentChunk
from documents.services import (
    create_document_chunks,
    extract_and_save_pages
)


class Command(BaseCommand):
    help = "Generate missing chunks for existing PDF documents"

    def handle(self, *args, **options):

        documents = Document.objects.all()

        total = documents.count()
        generated = 0
        skipped = 0
        failed = 0

        self.stdout.write(f"Total documents: {total}")

        for document in documents:

            try:
                chunk_count = DocumentChunk.objects.filter(
                    page__document=document
                ).count()

                # Skip documents that already have chunks
                if chunk_count > 0:
                    skipped += 1
                    self.stdout.write(
                        f"SKIPPED: {document.title}"
                    )
                    continue

                # Extract pages if they are missing
                if not DocumentPage.objects.filter(
                    document=document
                ).exists():

                    extract_and_save_pages(document)

                # Generate chunks
                created = create_document_chunks(document)

                if created > 0:
                    generated += 1
                    self.stdout.write(
                        self.style.SUCCESS(
                            f"GENERATED: {document.title} - "
                            f"{created} chunks"
                        )
                    )
                else:
                    failed += 1
                    self.stdout.write(
                        self.style.WARNING(
                            f"NO TEXT FOUND: {document.title}"
                        )
                    )

            except Exception as error:
                failed += 1
                self.stdout.write(
                    self.style.ERROR(
                        f"FAILED: {document.title} - {error}"
                    )
                )

        self.stdout.write("\n--- SUMMARY ---")
        self.stdout.write(f"Total documents: {total}")
        self.stdout.write(f"Generated: {generated}")
        self.stdout.write(f"Skipped: {skipped}")
        self.stdout.write(f"Failed / no text: {failed}")
