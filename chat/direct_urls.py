from django.urls import path

from . import views

app_name = "direct_messages"

urlpatterns = [
    path("student/messages/", views.StudentMessageInboxView.as_view(), name="student_inbox"),
    path(
        "student/messages/compose/",
        views.StudentMessageCreateView.as_view(),
        name="student_compose",
    ),
    path(
        "student/messages/<int:pk>/",
        views.FacultyMessageThreadView.as_view(),
        name="student_thread",
    ),
    path("faculty/messages/", views.FacultyMessageInboxView.as_view(), name="faculty_inbox"),
    path(
        "faculty/messages/<int:pk>/",
        views.FacultyMessageThreadView.as_view(),
        name="faculty_thread",
    ),
]
