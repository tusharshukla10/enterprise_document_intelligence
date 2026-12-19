from django.urls import path
from . import views

urlpatterns = [
    path("documents/", views.document_list, name='document-list'),
    path('documents/<int:document_id>/', views.document_details, name='document-details'),
    path('documents/<int:document_id>/status/', views.document_processing_status, name='document_processing_status'),
    path('documents/<int:document_id>/new-version/', views.upload_new_version, name='upload_new_version'),
    path('documents/<int:document_id>/versions/', views.document_versions, name='document_versions'),
    path('documents/<int:document_id>/compare/', views.compare_document_versions, name='compare_document_versions'),
]