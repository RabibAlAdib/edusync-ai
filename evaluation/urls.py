from django.urls import path

from . import views

app_name = "evaluation"

urlpatterns = [
    path("faculty/evaluations/", views.FacultyEvaluationListView.as_view(), name="faculty_list"),
    path(
        "faculty/evaluations/<int:pk>/",
        views.FacultyEvaluationReviewView.as_view(),
        name="faculty_review",
    ),
    path(
        "student/assignments/", views.StudentAssignmentsView.as_view(), name="student_assignments"
    ),
]
