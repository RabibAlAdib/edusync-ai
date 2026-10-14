from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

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
