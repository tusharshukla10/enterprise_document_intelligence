
from django.db import migrations


def create_fts5(apps, schema_editor):
    if schema_editor.connection.vendor != 'sqlite':
        return

    sql_statements = [
        """
        CREATE VIRTUAL TABLE documents_documentpage_fts
        USING fts5(
            extracted_text,
            content='documents_documentpage',
            content_rowid='id'
        );
        """,
        """
        CREATE TRIGGER documentpage_fts_insert
        AFTER INSERT ON documents_documentpage
        BEGIN
            INSERT INTO documents_documentpage_fts
            (rowid, extracted_text)
            VALUES (new.id, new.extracted_text);
        END;
        """,
        """
        CREATE TRIGGER documentpage_fts_delete
        AFTER DELETE ON documents_documentpage
        BEGIN
            INSERT INTO documents_documentpage_fts
            (documents_documentpage_fts, rowid, extracted_text)
            VALUES ('delete', old.id, old.extracted_text);
        END;
        """,
        """
        CREATE TRIGGER documentpage_fts_update
        AFTER UPDATE ON documents_documentpage
        BEGIN
            INSERT INTO documents_documentpage_fts
            (documents_documentpage_fts, rowid, extracted_text)
            VALUES ('delete', old.id, old.extracted_text);

            INSERT INTO documents_documentpage_fts
            (rowid, extracted_text)
            VALUES (new.id, new.extracted_text);
        END;
        """,
        """
        INSERT INTO documents_documentpage_fts
        (documents_documentpage_fts)
        VALUES ('rebuild');
        """
    ]

    with schema_editor.connection.cursor() as cursor:
        for statement in sql_statements:
            cursor.execute(statement)


def drop_fts5(apps, schema_editor):
    if schema_editor.connection.vendor != 'sqlite':
        return

    sql_statements = [
        "DROP TRIGGER IF EXISTS documentpage_fts_update;",
        "DROP TRIGGER IF EXISTS documentpage_fts_delete;",
        "DROP TRIGGER IF EXISTS documentpage_fts_insert;",
        "DROP TABLE IF EXISTS documents_documentpage_fts;"
    ]

    with schema_editor.connection.cursor() as cursor:
        for statement in sql_statements:
            cursor.execute(statement)


class Migration(migrations.Migration):

    dependencies = [
        ('documents', '0005_documentpage_page_doc_num_idx'),
    ]

    operations = [
        migrations.RunPython(create_fts5, drop_fts5),
    ]
