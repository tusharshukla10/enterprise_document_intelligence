
import time

from django.core.management.base import BaseCommand

from documents.models import DocumentChunk
from documents.services import generate_text_embedding


class Command(BaseCommand):
    help = "Generate or retry missing document chunk embeddings"

    def handle(self, *args, **options):

        chunks = DocumentChunk.objects.filter(
            embedding__isnull=True
        ).order_by("id")

        total = chunks.count()

        self.stdout.write(
            self.style.SUCCESS(
                f"Found {total} chunks without embeddings."
            )
        )

        processed = 0
        failed = 0

        for chunk in chunks.iterator(chunk_size=20):

            success = False

            # Try up to 3 times
            for attempt in range(1, 4):

                try:
                    embedding = generate_text_embedding(
                        chunk.content,
                        task_type="RETRIEVAL_DOCUMENT"
                    )

                    chunk.embedding = embedding

                    chunk.save(update_fields=["embedding"])

                    processed += 1
                    success = True

                    self.stdout.write(
                        f"Processed {processed}/{total}: "
                        f"Chunk ID {chunk.id}"
                    )

                    break

                except Exception as error:

                    self.stderr.write(
                        f"Chunk ID {chunk.id}, "
                        f"Attempt {attempt}/3 failed: {error}"
                    )

                    if attempt < 3:
                        time.sleep(2 ** attempt)

            if not success:
                failed += 1

        self.stdout.write("")

        self.stdout.write(
            self.style.SUCCESS(
                f"Completed. Successful: {processed}, "
                f"Failed: {failed}"
            )
        )
