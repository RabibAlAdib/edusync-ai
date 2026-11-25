from django.urls import path

from . import views

app_name = "portal"

urlpatterns = [
    path("", views.RootRedirectView.as_view(), name="root"),
    path("admin-portal/", views.AdminDashboardView.as_view(), name="admin_dashboard"),
    path("faculty/", views.FacultyDashboardView.as_view(), name="faculty_dashboard"),
    path("student/", views.StudentDashboardView.as_view(), name="student_dashboard"),
    path("settings/", views.SettingsView.as_view(), name="settings"),
    path(
        "settings/database-check/",
        views.AdminDatabaseCheckView.as_view(),
        name="database_check",
    ),
    path("admin-portal/secrets/", views.AdminSecretsView.as_view(), name="admin_secrets"),
    path(
        "admin-portal/secrets/upload/",
        views.AdminSecretsUploadView.as_view(),
        name="admin_secrets_upload",
    ),
]
