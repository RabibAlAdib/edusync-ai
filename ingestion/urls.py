from django.urls import path

from . import views

app_name = "ingestion"

urlpatterns = [
    path("faculty/courses/<int:pk>/sources/", views.FacultySourcesView.as_view(), name="faculty_sources"),
    path(
        "faculty/courses/<int:pk>/sources/sync/",
        views.FacultySyncNowView.as_view(),
        name="faculty_sync_now",
    ),
    path("api/ingestion/drive-webhook/", views.DriveWebhookView.as_view(), name="drive_webhook"),
]
