"""
chat — Faculty-facing URLs (Week 6), mounted separately from chat/urls.py
(the Student Chatbot) at config/urls.py's `faculty/chat/` prefix rather
than nested under `student/chat/` — a solution-format upload or chat
review screen under a "student" URL prefix would be a confusing path for
a faculty-only screen to live at. A distinct app namespace
("chat_faculty", not "chat") is required: Django's URL resolver doesn't
merge two include()s of the same app_name/namespace into one reversible
namespace (confirmed via `manage.py check`'s urls.W005 when this first
tried to share "chat") — views/templates reverse these as
`chat_faculty:<name>`, not `chat:<name>`.
"""

from django.urls import path

from . import views

app_name = "chat_faculty"

urlpatterns = [
    path(
        "solution-formats/<int:course_pk>/",
        views.FacultySolutionFormatListView.as_view(),
        name="faculty_solution_formats",
    ),
    path(
        "solution-formats/<int:course_pk>/upload/",
        views.FacultySolutionFormatUploadView.as_view(),
        name="faculty_solution_format_upload",
    ),
    path("review/", views.FacultyChatReviewView.as_view(), name="faculty_review"),
    path(
        "review/<int:pk>/",
        views.FacultyConversationDetailView.as_view(),
        name="faculty_conversation_detail",
    ),
]
