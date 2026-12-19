from django.urls import path, include
from . import views

urlpatterns = [
    path('', views.home, name = 'home'),
    path('upload/', views.upload_document, name = 'upload'),
    path('documents/', views.document_list, name = 'document_list'),
    path('documents/<int:document_id>/delete/', views.document_delete, name='document_delete'),
    path('documents/<int:document_id>/download/', views.download_document, name='download_document'),
    path('documents/<int:document_id>/view/', views.view_document, name='view_document'),
    path('documents/<int:document_id>/edit/', views.edit_document, name='edit_document'),
    path('document-search/', views.document_search, name='document_search'),
    path('pdf-content-search/', views.pdf_content_search, name='pdf_content_search'),
    path('documents/bulk-document-delete/', views.bulk_document_delete, name='bulk_document_delete'),
    path('documents/<int:document_id>/ask/', views.ask_document, name='ask_document'),
    path('universal-ai/', views.universal_ai, name='universal_ai'),
    path('universal-ai/delete/<int:session_id>/', views.delete_universal_chat, name='delete_universal_chat'),
    path('universal-ai/edit/<int:session_id>/', views.edit_universal_chat, name='edit_universal_chat'),
    path('universal-ai/search/', views.search_universal_ai_chat, name='search_universal_ai_chat'),
    path('documents/<int:document_id>/versions/', views.document_version_history, name='document_version_history'),
    path("api/", include('documents.api.urls'))

]
