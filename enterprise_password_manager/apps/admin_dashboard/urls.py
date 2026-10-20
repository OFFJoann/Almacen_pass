from django.urls import path
from . import views

app_name = 'admin_dashboard'

urlpatterns = [
    path('', views.dashboard, name='dashboard'),
    path('obsolete/', views.obsolete_records, name='obsolete'),
    path('obsolete/password/<uuid:pk>/delete/', views.obsolete_delete_password, name='obsolete_delete_password'),
    path('obsolete/password/<uuid:pk>/restore/', views.obsolete_restore_password, name='obsolete_restore_password'),
    path('obsolete/secret/<uuid:pk>/delete/', views.obsolete_delete_secret, name='obsolete_delete_secret'),
    path('obsolete/secret/<uuid:pk>/restore/', views.obsolete_restore_secret, name='obsolete_restore_secret'),
    path('backup/', views.backup_page, name='backup'),
    path('backup/download/', views.backup_download, name='backup_download'),
    path('backup/restore/', views.backup_restore, name='backup_restore'),
    path('api/', views.api_tokens_view, name='api_tokens'),
    path('api/<uuid:pk>/revoke/', views.api_token_revoke, name='api_token_revoke'),
    path('api/docs/', views.api_docs_view, name='api_docs'),
    path('reports/', views.detailed_report, name='reports'),
    path('reports/pdf/', views.detailed_report_pdf, name='reports_pdf'),
    path('devices/', views.device_approvals, name='devices'),
    path('devices/<uuid:pk>/<str:action>/', views.device_action, name='device_action'),
]
