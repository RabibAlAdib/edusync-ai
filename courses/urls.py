from django.urls import path

from . import views

app_name = "courses"

urlpatterns = [
    path("catalog/", views.CourseCatalogListView.as_view(), name="catalog"),
    # Faculty — Courses (#9)
    path("faculty/courses/", views.FacultyCourseListView.as_view(), name="faculty_list"),
    path(
        "faculty/courses/sections/<int:pk>/",
        views.FacultySectionDetailView.as_view(),
        name="faculty_section_detail",
    ),
    path("faculty/courses/add/", views.FacultyCourseCreateView.as_view(), name="faculty_add"),
    path("faculty/courses/<int:pk>/edit/", views.FacultyCourseUpdateView.as_view(), name="faculty_edit"),
    # Student — My Courses / Enrollment (#16)
    path("student/courses/", views.StudentMyCoursesView.as_view(), name="student_my_courses"),
    path("student/courses/browse/", views.StudentCourseBrowseView.as_view(), name="student_browse"),
    path("student/courses/<int:pk>/enroll/", views.EnrollView.as_view(), name="enroll"),
]
