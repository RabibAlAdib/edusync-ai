from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from accounts.models import AuditLog, Department
from portal.models import AppSecret
from portal.secrets import SecretsEncryptionNotConfiguredError, get_secret, set_secret

User = get_user_model()
TEST_KEY = Fernet.generate_key().decode()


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
            role: User.objects.create_user(
                username=f"{role}1", password="pw", role=role, department=dept
            )
            for role in ("admin", "faculty", "student")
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
                if role == "admin":
                    self.assertEqual(resp.context["student_count"], 1)
                    self.assertEqual(resp.context["faculty_count"], 1)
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
                self.assertEqual(
                    "Check database connection" in resp.content.decode(),
                    role == "admin",
                )
                self.client.logout()

    def test_admin_settings_show_live_account_and_profile_counts(self):
        self.client.force_login(self.users["admin"])
        first_response = self.client.get("/settings/")
        self.assertEqual(first_response.context["database_counts"]["student_accounts"], 1)
        self.assertEqual(first_response.context["database_counts"]["faculty_accounts"], 1)

        User.objects.create_user(username="student2", password="pw", role="student")
        refreshed_response = self.client.get("/settings/")
        self.assertEqual(refreshed_response.context["database_counts"]["student_accounts"], 2)

    def test_admin_can_check_database_connection(self):
        self.client.force_login(self.users["admin"])
        response = self.client.post("/settings/database-check/", follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Database connection succeeded")

    def test_only_admin_can_check_database_connection(self):
        self.client.force_login(self.users["student"])
        response = self.client.post("/settings/database-check/")
        self.assertEqual(response.status_code, 403)

    def test_root_redirects_authenticated_user_to_their_dashboard(self):
        self.client.force_login(self.users["faculty"])
        resp = self.client.get("/")
        self.assertRedirects(resp, "/faculty/")

    def test_root_redirects_anonymous_to_login(self):
        # Plain redirect, no ?next= — RoleLoginView.get_success_url() always
        # redirects by role and ignores "next", so there's nothing to carry.
        resp = self.client.get("/")
        self.assertRedirects(resp, "/accounts/login/")


@override_settings(SECRETS_ENCRYPTION_KEY=TEST_KEY)
class SecretsHelperTests(TestCase):
    """portal.secrets.set_secret/get_secret — the encrypted-at-rest round trip."""

    def test_round_trip_through_encryption(self):
        set_secret("OPENAI_API_KEY", "sk-test-12345")
        self.assertEqual(get_secret("OPENAI_API_KEY"), "sk-test-12345")
        # Stored value is actually encrypted, not plaintext, at rest.
        record = AppSecret.objects.get(name="OPENAI_API_KEY")
        self.assertNotIn("sk-test-12345", record.encrypted_value)

    def test_unset_name_falls_back_to_default(self):
        self.assertEqual(get_secret("OPENAI_API_KEY", "fallback"), "fallback")

    def test_set_secret_rejects_names_outside_the_allowlist(self):
        with self.assertRaises(ValueError):
            set_secret("DJANGO_SECRET_KEY", "nope")

    def test_updating_an_existing_name_overwrites_it(self):
        set_secret("OPENAI_API_KEY", "sk-old")
        set_secret("OPENAI_API_KEY", "sk-new")
        self.assertEqual(get_secret("OPENAI_API_KEY"), "sk-new")
        self.assertEqual(AppSecret.objects.filter(name="OPENAI_API_KEY").count(), 1)

    @override_settings(SECRETS_ENCRYPTION_KEY="")
    def test_set_secret_without_an_encryption_key_raises(self):
        with self.assertRaises(SecretsEncryptionNotConfiguredError):
            set_secret("OPENAI_API_KEY", "sk-test")

    def test_get_secret_falls_back_if_key_rotated_away(self):
        set_secret("OPENAI_API_KEY", "sk-test")
        with override_settings(SECRETS_ENCRYPTION_KEY=Fernet.generate_key().decode()):
            # Different key now configured than the one that encrypted this
            # value — must fail closed to the default, not raise or 500.
            self.assertEqual(get_secret("OPENAI_API_KEY", "fallback"), "fallback")


@override_settings(SECRETS_ENCRYPTION_KEY=TEST_KEY)
class AdminSecretsViewTests(TestCase):
    """Admin "Secrets" screen (list) and its upload endpoint."""

    @classmethod
    def setUpTestData(cls):
        dept = Department.objects.create(code="CSE", name="Computer Science & Engineering")
        cls.users = {
            role: User.objects.create_user(username=f"{role}2", password="pw", role=role, department=dept)
            for role in ("admin", "faculty", "student")
        }

    def test_anonymous_access_redirects_to_login(self):
        resp = self.client.get("/admin-portal/secrets/")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/accounts/login/", resp.url)

    def test_non_admin_roles_are_forbidden(self):
        for role in ("faculty", "student"):
            with self.subTest(role=role):
                self.client.force_login(self.users[role])
                resp = self.client.get("/admin-portal/secrets/")
                self.assertEqual(resp.status_code, 403)
                self.client.logout()

    def test_admin_sees_the_list_but_never_a_decrypted_value(self):
        set_secret("OPENAI_API_KEY", "sk-should-never-render")
        self.client.force_login(self.users["admin"])
        resp = self.client.get("/admin-portal/secrets/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "OPENAI_API_KEY")
        self.assertContains(resp, "Configured")
        self.assertNotContains(resp, "sk-should-never-render")

    def _upload(self, content: str):
        self.client.force_login(self.users["admin"])
        upload = SimpleUploadedFile("secrets.env", content.encode(), content_type="text/plain")
        return self.client.post("/admin-portal/secrets/upload/", {"env_file": upload})

    def test_upload_saves_recognized_non_empty_keys(self):
        resp = self._upload("OPENAI_API_KEY=sk-live-abc\nLLM_DEFAULT_PROVIDER=openai\n")
        self.assertRedirects(resp, "/admin-portal/secrets/")
        self.assertEqual(get_secret("OPENAI_API_KEY"), "sk-live-abc")
        self.assertEqual(get_secret("LLM_DEFAULT_PROVIDER"), "openai")

    def test_upload_ignores_comments_blank_lines_and_unrecognized_keys(self):
        resp = self._upload(
            "# a comment\n\nDJANGO_SECRET_KEY=should-never-be-settable-here\nOPENAI_API_KEY=sk-ok\n"
        )
        self.assertEqual(get_secret("OPENAI_API_KEY"), "sk-ok")
        self.assertFalse(AppSecret.objects.filter(name="DJANGO_SECRET_KEY").exists())
        messages = [m.message for m in resp.wsgi_request._messages]
        self.assertTrue(any("DJANGO_SECRET_KEY" in m for m in messages))

    def test_upload_skips_recognized_keys_with_empty_values(self):
        self._upload("OPENAI_API_KEY=\n")
        self.assertFalse(AppSecret.objects.filter(name="OPENAI_API_KEY").exists())

    def test_upload_writes_an_audit_log_entry_naming_keys_not_values(self):
        self._upload("OPENAI_API_KEY=sk-secret-value\n")
        entry = AuditLog.objects.get(action="secrets_updated")
        self.assertEqual(entry.actor, self.users["admin"])
        self.assertIn("OPENAI_API_KEY", entry.detail["updated"])
        self.assertNotIn("sk-secret-value", str(entry.detail))

    def test_upload_requires_admin_role(self):
        self.client.force_login(self.users["faculty"])
        upload = SimpleUploadedFile("secrets.env", b"OPENAI_API_KEY=sk-x\n", content_type="text/plain")
        resp = self.client.post("/admin-portal/secrets/upload/", {"env_file": upload})
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(AppSecret.objects.filter(name="OPENAI_API_KEY").exists())

    @override_settings(SECRETS_ENCRYPTION_KEY="")
    def test_upload_without_encryption_key_configured_saves_nothing(self):
        resp = self._upload("OPENAI_API_KEY=sk-x\n")
        self.assertRedirects(resp, "/admin-portal/secrets/")
        self.assertFalse(AppSecret.objects.filter(name="OPENAI_API_KEY").exists())
