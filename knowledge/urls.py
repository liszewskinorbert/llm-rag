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
