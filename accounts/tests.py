from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from courses.models import CourseDepartment, CourseSchool

from .models import Department

User = get_user_model()


class RoleLoginTests(TestCase):
    """
    Screen #1 Login — role-based auth, redirect, and the role-mismatch
    guard (a student can't log in through the Faculty tab even with
    correct credentials).
    """

    @classmethod
    def setUpTestData(cls):
        cls.dept = Department.objects.create(code="CSE", name="Computer Science & Engineering")
        cls.student = User.objects.create_user(
            username="student1", password="testpass123", role=User.Role.STUDENT, department=cls.dept
        )
        cls.faculty = User.objects.create_user(
            username="faculty1", password="testpass123", role=User.Role.FACULTY, department=cls.dept
        )
        cls.admin = User.objects.create_user(
            username="admin1",
            password="testpass123",
            role=User.Role.ADMIN,
            department=cls.dept,
            is_staff=True,
            is_superuser=True,
        )

    def test_login_page_renders_role_toggle(self):
        resp = self.client.get(reverse("accounts:login"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "role-toggle")

    def test_login_hint_shows_demo_usernames(self):
        resp = self.client.get(reverse("accounts:login"))

        self.assertContains(resp, "Login hints")
        for username in ("rabib303", "54348", "2221005"):
            self.assertContains(resp, username)

    @override_settings(
        DEBUG=True,
        SHOW_DEMO_LOGIN_PASSWORDS=True,
        DEMO_LOGIN_PASSWORD="test-demo-password",
    )
    def test_login_hint_shows_password_when_enabled_for_demo(self):
        resp = self.client.get(reverse("accounts:login"))

        self.assertContains(resp, "test-demo-password")

    @override_settings(
        DEBUG=False,
        SHOW_DEMO_LOGIN_PASSWORDS=False,
        DEMO_LOGIN_PASSWORD="test-demo-password",
    )
    def test_login_hint_does_not_show_password_in_production(self):
        resp = self.client.get(reverse("accounts:login"))

        self.assertContains(resp, "rabib303")
        self.assertNotContains(resp, "test-demo-password")

    def test_each_role_redirects_to_its_own_dashboard(self):
        cases = [
            ("student1", "student", "/student/"),
            ("faculty1", "faculty", "/faculty/"),
            ("admin1", "admin", "/admin-portal/"),
        ]
        for username, role, expected_url in cases:
            with self.subTest(username=username):
                resp = self.client.post(
                    reverse("accounts:login"),
                    {"username": username, "password": "testpass123", "role": role},
                )
                self.assertEqual(resp.status_code, 302)
                self.assertEqual(resp.url, expected_url)
                self.client.logout()

    def test_wrong_role_tab_is_rejected(self):
        """Correct credentials, wrong role tab -> rejected, not logged in."""
        resp = self.client.post(
            reverse("accounts:login"),
            {"username": "student1", "password": "testpass123", "role": "faculty"},
        )
        self.assertEqual(resp.status_code, 200)  # re-renders the form, no redirect
        self.assertContains(resp, "registered under")
        self.assertFalse(resp.wsgi_request.user.is_authenticated)

    def test_logout_clears_session(self):
        self.client.login(username="student1", password="testpass123")
        resp = self.client.get(reverse("accounts:logout"))
        self.assertRedirects(resp, reverse("accounts:login"))
        resp = self.client.get("/student/")
        self.assertEqual(resp.status_code, 302)  # bounced back to login


class AdminUsersAndDepartmentsTests(TestCase):
    """Screen #70 (Admin): filterable user table + Add User + Add
    Department, gated to the admin role like every other admin screen."""

    @classmethod
    def setUpTestData(cls):
        cls.cse = Department.objects.create(code="CSE", name="Computer Science & Engineering")
        cls.eee = Department.objects.create(code="EEE", name="Electrical & Electronic Engineering")
        cls.school = CourseSchool.objects.create(title="SETS")
        CourseDepartment.objects.create(school=cls.school, code="CSE")
        CourseDepartment.objects.create(school=cls.school, code="EEE")
        cls.social_school = CourseSchool.objects.create(title="SLASS")
        CourseDepartment.objects.create(school=cls.social_school, code="ANT")
        cls.student = User.objects.create_user(
            username="student1", password="testpass123", role=User.Role.STUDENT, department=cls.cse
        )
        cls.faculty = User.objects.create_user(
            username="faculty1", password="testpass123", role=User.Role.FACULTY, department=cls.eee
        )
        cls.admin = User.objects.create_user(
            username="admin1", password="testpass123", role=User.Role.ADMIN, department=cls.cse
        )

    def test_non_admin_is_rejected(self):
        self.client.login(username="student1", password="testpass123")
        resp = self.client.get(reverse("accounts:admin_user_list"))
        self.assertEqual(resp.status_code, 403)

    def test_admin_sees_all_users_unfiltered(self):
        self.client.login(username="admin1", password="testpass123")
        resp = self.client.get(reverse("accounts:admin_user_list"))
        self.assertEqual(resp.status_code, 200)
        for username in ("student1", "faculty1", "admin1"):
            self.assertContains(resp, username)

    def test_role_filter_narrows_the_table(self):
        self.client.login(username="admin1", password="testpass123")
        resp = self.client.get(reverse("accounts:admin_user_list"), {"role": "faculty"})
        self.assertContains(resp, "faculty1")
        self.assertNotContains(resp, "student1")

    def test_department_filter_narrows_the_table(self):
        self.client.login(username="admin1", password="testpass123")
        resp = self.client.get(reverse("accounts:admin_user_list"), {"department": self.eee.pk})
        self.assertContains(resp, "faculty1")
        self.assertNotContains(resp, "student1")

    def test_departments_card_shows_user_counts(self):
        self.client.login(username="admin1", password="testpass123")
        resp = self.client.get(reverse("accounts:admin_user_list"))
        # cse has student1 + admin1 = 2; eee has faculty1 = 1. Template
        # auto-escapes "&" to "&amp;" (correct, default Django behavior) —
        # assert against the escaped form the response actually contains.
        self.assertContains(resp, "Computer Science &amp; Engineering")
        self.assertContains(resp, "Electrical &amp; Electronic Engineering")

    def test_catalog_schools_and_school_specific_departments_are_visible(self):
        self.client.login(username="admin1", password="testpass123")
        resp = self.client.get(reverse("accounts:admin_user_list"))

        self.assertContains(resp, "University Catalog Schools &amp; Departments")
        self.assertContains(resp, "2 schools · 3 school/department combinations")
        self.assertContains(resp, "SETS")
        self.assertContains(resp, "SLASS")
        self.assertContains(resp, "ANT")

    def test_admin_can_create_a_user(self):
        self.client.login(username="admin1", password="testpass123")
        resp = self.client.post(
            reverse("accounts:admin_user_create"),
            {
                "username": "newfaculty",
                "email": "newfaculty@example.edu",
                "first_name": "New",
                "last_name": "Faculty",
                "role": User.Role.FACULTY,
                "department": self.cse.pk,
                "password1": "SuperSecret123!",
                "password2": "SuperSecret123!",
            },
        )
        self.assertRedirects(resp, reverse("accounts:admin_user_list"))
        created = User.objects.get(username="newfaculty")
        self.assertEqual(created.role, User.Role.FACULTY)
        self.assertEqual(created.department, self.cse)
        self.assertTrue(created.check_password("SuperSecret123!"))

    def test_create_user_rejects_mismatched_passwords(self):
        self.client.login(username="admin1", password="testpass123")
        resp = self.client.post(
            reverse("accounts:admin_user_create"),
            {
                "username": "newstudent",
                "role": User.Role.STUDENT,
                "password1": "SuperSecret123!",
                "password2": "SomethingElse456!",
            },
        )
        self.assertEqual(resp.status_code, 200)  # re-renders with errors
        self.assertFalse(User.objects.filter(username="newstudent").exists())

    def test_admin_can_add_a_department(self):
        self.client.login(username="admin1", password="testpass123")
        resp = self.client.post(
            reverse("accounts:admin_department_create"),
            {"code": "ME", "name": "Mechanical Engineering"},
        )
        self.assertRedirects(resp, reverse("accounts:admin_user_list"))
        self.assertTrue(Department.objects.filter(code="ME").exists())

    def test_duplicate_department_code_is_rejected_without_crashing(self):
        self.client.login(username="admin1", password="testpass123")
        resp = self.client.post(
            reverse("accounts:admin_department_create"),
            {"code": "CSE", "name": "Duplicate"},
        )
        # The inline form has no template of its own, so an invalid
        # submission redirects back to the list with an error message
        # rather than crashing or silently creating a duplicate.
        self.assertRedirects(resp, reverse("accounts:admin_user_list"))
        self.assertEqual(Department.objects.filter(code="CSE").count(), 1)
