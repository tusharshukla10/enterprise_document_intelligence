
from django.db import transaction
from django.db.models import Max
from django.shortcuts import get_object_or_404

from rest_framework import status
from rest_framework.decorators import (
    api_view,
    permission_classes,
    parser_classes,
)
from rest_framework.parsers import MultiPartParser, FormParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
import difflib

from documents.models import Document, DocumentPage
from documents.api.serializers import DocumentSerializer
from documents.tasks import process_document


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def document_list(request):

    documents = Document.objects.filter(
        uploaded_by=request.user,
        is_current=True
    ).order_by('-uploaded_at')

    serializer = DocumentSerializer(documents, many=True)

    return Response(serializer.data)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def document_details(request, document_id):

    document = get_object_or_404(
        Document,
        id=document_id,
        uploaded_by=request.user
    )

    serializer = DocumentSerializer(document)

    return Response(serializer.data)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def document_processing_status(request, document_id):

    document = get_object_or_404(
        Document,
        id=document_id,
        uploaded_by=request.user
    )

    return Response({
        'status': document.processing_status
    })



# Upload a new version of an existing document
@api_view(['POST'])
@permission_classes([IsAuthenticated])
@parser_classes([MultiPartParser, FormParser])
def upload_new_version(request, document_id):

    selected_document = get_object_or_404(
        Document,
        id=document_id,
        uploaded_by=request.user
    )

    serializer = DocumentSerializer(data=request.data)

    if not serializer.is_valid():
        return Response(
            serializer.errors,
            status=status.HTTP_400_BAD_REQUEST
        )

    with transaction.atomic():

        root_document_id = (
            selected_document.root_document_id
            or selected_document.id
        )

        # Lock the root record to prevent simultaneous version creation
        root_document = Document.objects.select_for_update().get(
            id=root_document_id,
            uploaded_by=request.user
        )

        latest_version = Document.objects.filter(
            document_group=root_document.document_group
        ).aggregate(
            latest_version=Max('version_number')
        )['latest_version']

        new_version = serializer.save(
            uploaded_by=request.user,
            document_group=root_document.document_group,
            root_document=root_document,
            version_number=latest_version + 1,
            is_current=False
        )

        transaction.on_commit(
            lambda: process_document.delay(new_version.id)
        )

    return Response(
        DocumentSerializer(new_version).data,
        status=status.HTTP_201_CREATED
    )


# Retrieve all versions of a document
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def document_versions(request, document_id):

    document = get_object_or_404(
        Document,
        id=document_id,
        uploaded_by=request.user
    )

    root_document_id = (
        document.root_document_id or document.id
    )

    versions = Document.objects.filter(
        document_group=document.document_group,
        uploaded_by=request.user
    ).order_by('version_number')

    serializer = DocumentSerializer(versions, many=True)

    return Response(serializer.data)
@api_view(['POST'])
@permission_classes([IsAuthenticated])
def compare_document_versions(request, document_id):
    """Compare the extracted text of two document versions."""

    # Get the selected document and verify ownership.
    document = get_object_or_404(
        Document,
        id=document_id,
        uploaded_by=request.user
    )

    # Get version numbers from the request.
    version_1 = request.data.get('version_1')
    version_2 = request.data.get('version_2')

    if version_1 is None or version_2 is None:
        return Response(
            {'error': 'Both version_1 and version_2 are required.'},
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        version_1 = int(version_1)
        version_2 = int(version_2)
    except (ValueError, TypeError):
        return Response(
            {'error': 'Version numbers must be integers.'},
            status=status.HTTP_400_BAD_REQUEST
        )

    if version_1 == version_2:
        return Response(
            {'error': 'Please select two different versions.'},
            status=status.HTTP_400_BAD_REQUEST
        )

    # Find both versions from the same document group.
    first_document = get_object_or_404(
        Document,
        document_group=document.document_group,
        version_number=version_1,
        uploaded_by=request.user
    )

    second_document = get_object_or_404(
        Document,
        document_group=document.document_group,
        version_number=version_2,
        uploaded_by=request.user
    )

    # Get extracted text for both versions.
    first_pages = {
        page.page_number: page.extracted_text
        for page in first_document.pages.all()
    }

    second_pages = {
        page.page_number: page.extracted_text
        for page in second_document.pages.all()
    }

    all_page_numbers = sorted(
        set(first_pages) | set(second_pages)
    )

    comparison_results = []

    for page_number in all_page_numbers:

        old_text = first_pages.get(page_number, '')
        new_text = second_pages.get(page_number, '')

        old_lines = old_text.splitlines()
        new_lines = new_text.splitlines()

        matcher = difflib.SequenceMatcher(
            None,
            old_lines,
            new_lines
        )

        changes = []

        for tag, i1, i2, j1, j2 in matcher.get_opcodes():

            if tag == 'equal':
                continue

            if tag == 'replace':
                change_type = 'changed'
            elif tag == 'delete':
                change_type = 'removed'
            else:
                change_type = 'added'

            changes.append({
                'type': change_type,
                'old_text': old_lines[i1:i2],
                'new_text': new_lines[j1:j2]
            })

        if changes:
            comparison_results.append({
                'page_number': page_number,
                'changes': changes
            })

    return Response({
        'document_title': document.title,
        'version_1': first_document.version_number,
        'version_2': second_document.version_number,
        'total_changed_pages': len(comparison_results),
        'pages': comparison_results
    })
