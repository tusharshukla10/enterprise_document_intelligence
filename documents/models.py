from django.db import models
from django.conf import settings
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVector
import uuid

class Document(models.Model):
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    file = models.FileField(upload_to='documents/')
    uploaded_at = models.DateField(auto_now_add=True)

    PROCESSING_STATUS = [
        ('PENDING', 'Pending'),
        ('PROCESSING', 'Processing'),
        ('COMPLETED', 'Completed'),
        ('FAILED', 'Failed'),
    ]

    processing_status = models.CharField(
        max_length=20,
        choices=PROCESSING_STATUS,
        default='PENDING'
    )
    root_document = models.ForeignKey(
        'self',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='versions'
    )

    version_number = models.PositiveIntegerField(default=1)

    is_current = models.BooleanField(default=True)

    document_group = models.UUIDField(
        default=uuid.uuid4,
        editable=False,
        db_index=True
    )

    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='documents',
        null=True,
        blank=True
    )

    class Meta:
        indexes = [
            models.Index(
                fields=['uploaded_by', 'uploaded_at'],
                name='doc_user_date_idx'
            )
        ]

    def __str__(self):
        return self.title

class DocumentPage(models.Model):

    document = models.ForeignKey(
        Document,
        on_delete=models.CASCADE,
        related_name='pages'
    )

    page_number = models.PositiveIntegerField()

    extracted_text = models.TextField(blank=True)

    class Meta:
        unique_together = ('document', 'page_number')
        ordering = ['page_number']

        indexes = [
            models.Index(
                fields=['document', 'page_number'],
                name='page_doc_num_idx'
            ),
            GinIndex(
                SearchVector('extracted_text', config='simple'),
                name='page_text_search_gin'
            )
        ]
    def __str__(self):
        return f"{self.document.title} - Page {self.page_number}"


class DocumentChunk(models.Model):

    page = models.ForeignKey(
        DocumentPage,
        on_delete=models.CASCADE,
        related_name='chunks'
    )

    chunk_index = models.PositiveIntegerField()

    content = models.TextField()
    embedding = models.JSONField(
        null=True,
        blank=True
    )

    
    class Meta:
        ordering = ['page', 'chunk_index']

        constraints = [
            models.UniqueConstraint(
                fields=['page', 'chunk_index'],
                name='unique_page_chunk'
            )
        ]

        indexes = [
            models.Index(
                fields=['page', 'chunk_index'],
                name='chunk_page_idx'
            ),
            GinIndex(
                SearchVector('content', config='simple'),
                name='chunk_content_search_gin'
            )
        ]


    def __str__(self):
        return f"{self.page} - Chunk {self.chunk_index}"



class ChatHistory(models.Model):

    document = models.ForeignKey(
        Document,
        on_delete=models.CASCADE,
        related_name='chat_history'
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='document_chat_history'
    )

    question = models.TextField()

    answer = models.TextField()

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']
        indexes = [
            models.Index(
                fields=['user', 'document', 'created_at'],
                name='chat_user_doc_date_idx'
            )
        ]

    def __str__(self):
        return f"{self.user} - {self.document.title}"

class UniversalChatSession(models.Model):

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='universal_chat_sessions'
    )

    title = models.CharField(
        max_length=200,
        default="New Chat"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']
        indexes = [
            models.Index(
                fields=['user', 'updated_at'],
                name='universal_session_user_idx'
            )
        ]

    def __str__(self):
        return f"{self.title} - {self.user}"
class UniversalChatHistory(models.Model):

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='universal_chat_history'
    )
    session = models.ForeignKey(
                UniversalChatSession,
                on_delete=models.CASCADE,
                related_name='messages',
                null=True,
                blank=True
    )

    question = models.TextField()

    answer = models.TextField()

    sources = models.JSONField(default=list, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    

    class Meta:
        ordering = ['created_at']
        indexes = [
            models.Index(
                fields=['user', 'created_at'],
                name='universal_chat_user_date_idx'
            )
        ]

    def __str__(self):
        return f"Universal Chat - {self.user}"


    



# Create your models here.
