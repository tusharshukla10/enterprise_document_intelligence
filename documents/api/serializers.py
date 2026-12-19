from rest_framework import serializers
from documents.models import Document


class DocumentSerializer(serializers.ModelSerializer):

    class Meta:
        model = Document
        fields = [
            'id',
            'title',
            'description',
            'file',
            'uploaded_at',
            'uploaded_by',
            'document_group',
            'root_document',
            'version_number',
            'is_current',
            'processing_status',
        ]

        read_only_fields = [
            'id',
            'uploaded_at',
            'uploaded_by',
            'document_group',
            'root_document',
            'version_number',
            'is_current',
            'processing_status',
        ]

    def validate_file(self, value):
        """Validate the uploaded PDF."""

        if not value.name.lower().endswith('.pdf'):
            raise serializers.ValidationError(
                "Only PDF files are allowed."
            )

        if value.size > 5 * 1024 * 1024:
            raise serializers.ValidationError(
                "File must be less than 5 MB."
            )

        return value