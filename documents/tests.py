
from django.test import TestCase
from django.db import connection

from .models import Document, DocumentPage


class DocumentPageFTSTests(TestCase):

    def setUp(self):
        self.document = Document.objects.create(
            title="Test Document",
            file="documents/test.pdf"
        )

    def search_fts(self, phrase):
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT rowid
                FROM documents_documentpage_fts
                WHERE documents_documentpage_fts MATCH %s
            """, [f'"{phrase}"'])

            return [row[0] for row in cursor.fetchall()]

    def test_insert_page(self):
        page = DocumentPage.objects.create(
            document=self.document,
            page_number=1,
            extracted_text="Quantum computing architecture"
        )

        results = self.search_fts("Quantum computing")

        self.assertIn(page.id, results)

    def test_update_page(self):
        page = DocumentPage.objects.create(
            document=self.document,
            page_number=2,
            extracted_text="Machine learning basics"
        )

        page.extracted_text = "Deep learning architecture"
        page.save()

        self.assertNotIn(
            page.id,
            self.search_fts("Machine learning")
        )

        self.assertIn(
            page.id,
            self.search_fts("Deep learning")
        )

    def test_delete_document(self):
        page = DocumentPage.objects.create(
            document=self.document,
            page_number=3,
            extracted_text="Artificial intelligence systems"
        )

        self.document.delete()

        self.assertNotIn(
            page.id,
            self.search_fts("Artificial intelligence")
        )
