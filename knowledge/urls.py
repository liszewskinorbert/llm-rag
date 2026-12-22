from django.urls import path
from . import views

urlpatterns = [
    path('', views.home, name='home'),
    path('upload/', views.upload, name='upload'),
    path('indexing/start/', views.start_indexing, name='start_indexing'),
    path('indexing/status/', views.indexing_status, name='indexing_status'),
    path('delete/<int:pk>/', views.delete, name='delete'),
    path('document/<int:pk>/', views.download_document, name='download_document'),
    path('document/<int:pk>/markdown/', views.preview_document, name='preview_document'),
    path('stats/', views.statistics, name='statistics'),
    path('history/', views.history, name='history'),
    path('feedback/<int:pk>/', views.feedback, name='feedback'),
    path('folders/add/', views.add_folder, name='add_folder'),
    path('folders/<int:pk>/delete/', views.delete_folder, name='delete_folder'),
    path('folders/<int:pk>/sync/', views.sync_folder_now, name='sync_folder_now'),
]

urlpatterns += [
    path('quality/', views.quality_dashboard, name='quality_dashboard'),
    path('quality/add/', views.quality_add_case, name='quality_add_case'),
]

# cpu_rag: osobna biblioteka dokumentów
from . import workbench_documents
urlpatterns += [
    path('documents/', workbench_documents.documents, name='documents'),
    path('documents/check/', workbench_documents.documents_check, name='documents_check'),
    path('documents/models/', workbench_documents.models_status, name='models_status'),
    path('documents/<int:pk>/edit/', workbench_documents.document_edit, name='document_edit'),
    path('documents/<int:pk>/text/', workbench_documents.document_text, name='document_text'),
    path('documents/<int:pk>/upgrade/', workbench_documents.documents_upgrade, name='documents_upgrade'),
    path('documents/upload/', workbench_documents.documents_upload, name='documents_upload'),
    path('documents/start/', workbench_documents.documents_start, name='documents_start'),
    path('documents/status/', workbench_documents.documents_status, name='documents_status'),
    path('documents/<int:pk>/retry/', workbench_documents.documents_retry, name='documents_retry'),
    path('documents/<int:pk>/delete/', workbench_documents.documents_delete, name='documents_delete'),
]

from .review_views import review_document
urlpatterns += [path('documents/<int:pk>/review/', review_document, name='review_document')]
