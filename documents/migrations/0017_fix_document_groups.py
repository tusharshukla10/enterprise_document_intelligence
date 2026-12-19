
import uuid

from django.db import migrations


def fix_document_groups(apps, schema_editor):
    Document = apps.get_model('documents', 'Document')

    for document in Document.objects.all().iterator():
        document.document_group = uuid.uuid4()
        document.save(update_fields=['document_group'])


class Migration(migrations.Migration):

    dependencies = [
        ('documents', '0016_document_document_group'),
    ]

    operations = [
        migrations.RunPython(
            fix_document_groups,
            migrations.RunPython.noop
        ),
    ]
