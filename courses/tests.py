import csv
import datetime
import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management.base import CommandError
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import Department

from .management.commands.import_university_course_dataset import (
    CSV_COLUMNS,
    Command as ImportCourseDatasetCommand,
)
from .models import (
    Course,
    CourseCatalogEntry,
    CourseDepartment,
    CourseSchool,
    Enrollment,
)

User = get_user_model()


class CourseDatasetCsvParserTests(SimpleTestCase):
    def _write_csv(self, directory, rows, columns=CSV_COLUMNS):
        path = Path(directory) / "course_info.csv"
        with path.open("w", encoding="utf-8", newline="") as destination:
            writer = csv.DictWriter(destination, fieldnames=columns)
            writer.writeheader()
            writer.writerows(rows)
        return path

    def _sample_row(self, **overrides):
        row = {
            "School_Title": "SETS",
            "Course_Id": "CSE101",
            "Cooffered_With": "CSE101, CSC101",
            "Credit_Hour": "3",
            "Course_Name": "Introduction to Computing",
            "Prerequisite_Course": "None",
            "Credit": "3",
            "Dept_Code": "CSE",
        }
        row.update(overrides)
        return row

    def test_reads_all_csv_fields_and_converts_numeric_values(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._write_csv(directory, [self._sample_row()])
            rows = ImportCourseDatasetCommand()._read_rows(path)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["School_Title"], "SETS")
        self.assertEqual(rows[0]["Course_Name"], "Introduction to Computing")
        self.assertEqual(rows[0]["Cooffered_With"], "CSE101, CSC101")
        self.assertEqual(rows[0]["Prerequisite_Course"], "None")
        self.assertEqual(rows[0]["Credit_Hour"], 3)
        self.assertEqual(rows[0]["Credit"], 3)

    def test_rejects_duplicate_course_ids_before_import(self):
        row = self._sample_row()
        with tempfile.TemporaryDirectory() as directory:
            path = self._write_csv(directory, [row, row])
            with self.assertRaisesMessage(CommandError, "duplicates Course_Id"):
                ImportCourseDatasetCommand()._read_rows(path)


class CourseCatalogViewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        school = CourseSchool.objects.create(title="SETS")
        department = CourseDepartment.objects.create(school=school, code="CSE")
        CourseCatalogEntry.objects.create(
            department=department,
            course_id="CSE101",
            cooffered_with="CSE101, CSC101",
            credit_hour=3,
            course_name="Introduction to Computing",
            prerequisite_course="None",
            credit=3,
        )
        cls.user = User.objects.create_user(username="catalog_student", password="pw", role="student")

    def test_catalog_requires_login(self):
        response = self.client.get(reverse("courses:catalog"))

        self.assertRedirects(response, "/accounts/login/?next=/catalog/")

    def test_catalog_renders_database_fields(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("courses:catalog"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Introduction to Computing")
        self.assertContains(response, "CSE101, CSC101")
        self.assertContains(response, "SETS")
        self.assertContains(response, "CSE")
        self.assertEqual(response.context["result_count"], 1)

    def test_catalog_search_filters_database_results(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("courses:catalog"), {"q": "computing"})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "CSE101")
        self.assertEqual(response.context["result_count"], 1)


class CourseModelTests(TestCase):
    def setUp(self):
        self.dept = Department.objects.create(code="CSE", name="Computer Science & Engineering")
        self.faculty = User.objects.create_user(
            username="f1", password="pw", role="faculty", department=self.dept
        )

    def test_hidden_course_not_visible_to_students(self):
        course = Course.objects.create(
            department=self.dept, owner=self.faculty, title="X", code="CSE101", is_student_visible=False
        )
        self.assertFalse(course.is_visible_to_students())

    def test_visible_course_with_no_release_date_is_visible(self):
        course = Course.objects.create(
            department=self.dept, owner=self.faculty, title="X", code="CSE102", is_student_visible=True
        )
        self.assertTrue(course.is_visible_to_students())

    def test_visible_course_with_future_release_date_is_hidden(self):
        tomorrow = timezone.localdate() + datetime.timedelta(days=1)
        course = Course.objects.create(
            department=self.dept,
            owner=self.faculty,
            title="X",
            code="CSE103",
            is_student_visible=True,
            release_date=tomorrow,
        )
        self.assertFalse(course.is_visible_to_students())

    def test_visible_course_with_past_release_date_is_visible(self):
        yesterday = timezone.localdate() - datetime.timedelta(days=1)
        course = Course.objects.create(
            department=self.dept,
            owner=self.faculty,
            title="X",
            code="CSE104",
            is_student_visible=True,
            release_date=yesterday,
        )
        self.assertTrue(course.is_visible_to_students())

    def test_duplicate_course_code_in_same_department_rejected(self):
        Course.objects.create(department=self.dept, owner=self.faculty, title="A", code="CSE105")
        # Wrapped in its own atomic block: a raw IntegrityError from the DB
        # would otherwise poison the outer test transaction for anything
        # after it (harmless here since it's the last line, but this is
        # the correct pattern regardless).
        with self.assertRaises(IntegrityError), transaction.atomic():
            Course.objects.create(department=self.dept, owner=self.faculty, title="B", code="CSE105")


class FacultyCourseCRUDTests(TestCase):
    """FR-005: a Faculty user may only view/modify courses they own."""

    def setUp(self):
        self.dept = Department.objects.create(code="CSE", name="Computer Science & Engineering")
        self.f1 = User.objects.create_user(username="f1", password="pw", role="faculty", department=self.dept)
        self.f2 = User.objects.create_user(username="f2", password="pw", role="faculty", department=self.dept)
        self.course = Course.objects.create(department=self.dept, owner=self.f1, title="X", code="CSE201")

    def test_owner_sees_own_course_in_list(self):
        self.client.force_login(self.f1)
        resp = self.client.get("/faculty/courses/")
        self.assertContains(resp, "CSE201")

    def test_non_owner_does_not_see_other_faculty_course(self):
        self.client.force_login(self.f2)
        resp = self.client.get("/faculty/courses/")
        self.assertNotContains(resp, "CSE201")

    def test_non_owner_cannot_edit_another_faculty_course(self):
        self.client.force_login(self.f2)
        resp = self.client.get(f"/faculty/courses/{self.course.pk}/edit/")
        self.assertEqual(resp.status_code, 404)

    def test_create_course_assigns_current_user_as_owner(self):
        self.client.force_login(self.f1)
        resp = self.client.post(
            "/faculty/courses/add/",
            {"code": "CSE202", "title": "New Course", "description": "", "drive_folder_link": ""},
        )
        self.assertEqual(resp.status_code, 302)
        created = Course.objects.get(code="CSE202")
        self.assertEqual(created.owner, self.f1)
        self.assertEqual(created.department, self.dept)

    def test_student_cannot_access_faculty_course_list(self):
        student = User.objects.create_user(username="s1", password="pw", role="student", department=self.dept)
        self.client.force_login(student)
        resp = self.client.get("/faculty/courses/")
        self.assertEqual(resp.status_code, 403)


class StudentEnrollmentTests(TestCase):
    def setUp(self):
        self.dept = Department.objects.create(code="CSE", name="Computer Science & Engineering")
        self.faculty = User.objects.create_user(
            username="f1", password="pw", role="faculty", department=self.dept
        )
        self.student = User.objects.create_user(
            username="s1", password="pw", role="student", department=self.dept
        )
        self.visible_course = Course.objects.create(
            department=self.dept,
            owner=self.faculty,
            title="Visible",
            code="CSE301",
            is_student_visible=True,
        )
        self.hidden_course = Course.objects.create(
            department=self.dept, owner=self.faculty, title="Hidden", code="CSE302", is_student_visible=False
        )

    def test_browse_shows_only_visible_courses(self):
        self.client.force_login(self.student)
        resp = self.client.get("/student/courses/browse/")
        self.assertContains(resp, "CSE301")
        self.assertNotContains(resp, "CSE302")

    def test_enroll_creates_enrollment_and_redirects(self):
        self.client.force_login(self.student)
        resp = self.client.post(f"/student/courses/{self.visible_course.pk}/enroll/")
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(Enrollment.objects.filter(student=self.student, course=self.visible_course).exists())

    def test_cannot_enroll_in_hidden_course_via_direct_post(self):
        self.client.force_login(self.student)
        resp = self.client.post(f"/student/courses/{self.hidden_course.pk}/enroll/")
        self.assertEqual(resp.status_code, 404)
        self.assertFalse(Enrollment.objects.filter(student=self.student, course=self.hidden_course).exists())

    def test_enrolled_course_drops_out_of_browse_list(self):
        Enrollment.objects.create(student=self.student, course=self.visible_course)
        self.client.force_login(self.student)
        resp = self.client.get("/student/courses/browse/")
        self.assertNotContains(resp, "CSE301")

    def test_my_courses_lists_enrollment(self):
        Enrollment.objects.create(student=self.student, course=self.visible_course)
        self.client.force_login(self.student)
        resp = self.client.get("/student/courses/")
        self.assertContains(resp, "CSE301")

    def test_duplicate_enroll_is_idempotent(self):
        self.client.force_login(self.student)
        self.client.post(f"/student/courses/{self.visible_course.pk}/enroll/")
        self.client.post(f"/student/courses/{self.visible_course.pk}/enroll/")
        self.assertEqual(
            Enrollment.objects.filter(student=self.student, course=self.visible_course).count(), 1
        )
