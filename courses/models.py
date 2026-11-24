"""
courses — Course and Enrollment.

Per the Development Implementation Plan Section 4 checklist: Course
belongs to a Department and an owning Faculty User and holds the
registered Drive-folder reference, visibility flag, and release date
(FR-006, FR-014 — the same Student-Visible/release-date pattern FR-014
defines at file level, applied at course level per Week 3's scope).
Enrollment links a Student to a Course.
"""

from django.conf import settings
from django.db import models


class CourseSchool(models.Model):
    """A school from the university course catalog dataset."""

    title = models.CharField(max_length=50, unique=True)

    class Meta:
        ordering = ["title"]

    def __str__(self) -> str:
        return self.title


class CourseDepartment(models.Model):
    """A dataset department, scoped to a school."""

    school = models.ForeignKey(CourseSchool, on_delete=models.PROTECT, related_name="departments")
    code = models.CharField(max_length=20)

    class Meta:
        ordering = ["school__title", "code"]
        constraints = [
            models.UniqueConstraint(fields=["school", "code"], name="unique_catalog_department_per_school")
        ]

    def __str__(self) -> str:
        return f"{self.school.title} — {self.code}"


class CourseCatalogEntry(models.Model):
    """A course row from the university dataset, separate from faculty-owned courses."""

    department = models.ForeignKey(CourseDepartment, on_delete=models.PROTECT, related_name="courses")
    course_id = models.CharField(max_length=20, unique=True)
    cooffered_with = models.TextField()
    credit_hour = models.PositiveSmallIntegerField()
    course_name = models.CharField(max_length=255)
    prerequisite_course = models.CharField(max_length=255)
    credit = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ["department__school__title", "department__code", "course_id"]

    def __str__(self) -> str:
        return f"{self.course_id} — {self.course_name}"


class Course(models.Model):
    department = models.ForeignKey(
        "accounts.Department", on_delete=models.PROTECT, related_name="courses"
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="owned_courses",
        limit_choices_to={"role": "faculty"},
        help_text="The Faculty user who owns/manages this course (FR-005).",
    )
    title = models.CharField(max_length=200)
    code = models.CharField(max_length=20, help_text="e.g. CSE327")
    description = models.TextField(blank=True)

    # FR-006: one main Drive folder per course. Just a saved link for now —
    # the ingestion app (Week 4) is what actually crawls it.
    drive_folder_link = models.URLField(
        blank=True, help_text="Main Google Drive folder for this course's resources (FR-006)."
    )

    # Course-level Student-Visible / release-date toggle (Week 3 scope),
    # the same pattern FR-014 defines per indexed file.
    is_student_visible = models.BooleanField(default=False)
    release_date = models.DateField(
        null=True,
        blank=True,
        help_text="Optional. Before this date a Student-Visible course is still treated as hidden.",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["code"]
        constraints = [
            models.UniqueConstraint(fields=["department", "code"], name="unique_course_code_per_department")
        ]

    def __str__(self) -> str:
        return f"{self.code} — {self.title}"

    def is_visible_to_students(self) -> bool:
        """True only once both the visibility toggle and the release date allow it."""
        if not self.is_student_visible:
            return False
        if self.release_date is None:
            return True
        from django.utils import timezone

        return timezone.localdate() >= self.release_date


class Enrollment(models.Model):
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="enrollments",
        limit_choices_to={"role": "student"},
    )
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="enrollments")
    enrolled_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-enrolled_at"]
        constraints = [
            models.UniqueConstraint(fields=["student", "course"], name="unique_enrollment_per_student_course")
        ]

    def __str__(self) -> str:
        return f"{self.student} in {self.course}"
