from django.contrib.auth import get_user_model
from django.test import TestCase

from accounts.models import Department

User = get_user_model()


class RoleDashboardAccessTests(TestCase):
    """
    Screens #2/#8/#15 (role dashboards) and #21 (shared Settings) — each
    dashboard is gated to its own role, anonymous access bounces to
    login, and a wrong-role authenticated user gets 403, not the page.
    """

    @classmethod
    def setUpTestData(cls):
        dept = Department.objects.create(code="CSE", name="Computer Science & Engineering")
        cls.users = {
            "admin": User.objects.create_user(username="admin1", password="pw", role="admin", department=dept),
            "faculty": User.objects.create_user(username="faculty1", password="pw", role="faculty", department=dept),
            "student": User.objects.create_user(username="student1", password="pw", role="student", department=dept),
        }

    DASHBOARD_URL = {"admin": "/admin-portal/", "faculty": "/faculty/", "student": "/student/"}

    def test_anonymous_access_redirects_to_login(self):
        for url in self.DASHBOARD_URL.values():
            with self.subTest(url=url):
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 302)
                self.assertIn("/accounts/login/", resp.url)

    def test_own_dashboard_renders_for_each_role(self):
        for role, url in self.DASHBOARD_URL.items():
            with self.subTest(role=role):
                self.client.force_login(self.users[role])
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 200)
                self.assertContains(resp, self.users[role].username)
                self.client.logout()

    def test_cross_role_access_is_forbidden(self):
        self.client.force_login(self.users["student"])
        resp = self.client.get(self.DASHBOARD_URL["admin"])
        self.assertEqual(resp.status_code, 403)

    def test_settings_renders_for_every_role(self):
        for role in self.DASHBOARD_URL:
            with self.subTest(role=role):
                self.client.force_login(self.users[role])
                resp = self.client.get("/settings/")
                self.assertEqual(resp.status_code, 200)
                self.client.logout()

    def test_root_redirects_authenticated_user_to_their_dashboard(self):
        self.client.force_login(self.users["faculty"])
        resp = self.client.get("/")
        self.assertRedirects(resp, "/faculty/")

    def test_root_redirects_anonymous_to_login(self):
        # Plain redirect, no ?next= — RoleLoginView.get_success_url() always
        # redirects by role and ignores "next", so there's nothing to carry.
        resp = self.client.get("/")
        self.assertRedirects(resp, "/accounts/login/")
