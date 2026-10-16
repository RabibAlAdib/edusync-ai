"""
Ingestion pipeline tests.

Run against the real MockDriveProvider and a temp directory standing in
for settings.MOCK_DRIVE_ROOT — not a mocked-out provider interface, so
these exercise the actual file-walk/hash/extract/chunk code, same as
Week 3's tests exercised real PostgreSQL rather than a fake ORM. Only
llm.generate_embedding/analyze_image are the Week-2 stubs they already
are everywhere else in the project — that's the one boundary these tests
don't (and shouldn't) fake past, since real provider wiring is a
separate, explicitly-tracked blocker (see the progress tracker).
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from accounts.models import Department
from courses.models import Course
from portal.secrets import set_secret

from .chunking import chunk_text
from .models import Chunk, DriveFolder, SourceFile
from .providers import DriveNotConfiguredError, GoogleDriveProvider, MockDriveProvider
from .services import sync_course_folder

User = get_user_model()


class ChunkTextTests(TestCase):
    def test_short_text_is_a_single_chunk(self):
        self.assertEqual(chunk_text("hello world"), ["hello world"])

    def test_empty_text_produces_no_chunks(self):
        self.assertEqual(chunk_text("   "), [])

    def test_long_text_is_split_with_overlap(self):
        text = " ".join(f"word{i}" for i in range(400))  # ~2800 chars
        chunks = chunk_text(text, size=800, overlap=100)
        self.assertGreater(len(chunks), 1)
        # Every chunk after the first should share some trailing words of
        # the previous chunk with its own leading words (the overlap).
        self.assertTrue(any(w in chunks[0] for w in chunks[1].split()[:3]))

    def test_rejects_overlap_not_smaller_than_size(self):
        with self.assertRaises(ValueError):
            chunk_text("x" * 50, size=100, overlap=100)


class MockDriveProviderTests(TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / "FOLDER1").mkdir()
        (self.tmp / "FOLDER1" / "notes.txt").write_text("hello from drive")
        self.settings_override = override_settings(MOCK_DRIVE_ROOT=str(self.tmp))
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)

    def test_parse_folder_id_takes_last_path_segment(self):
        provider = MockDriveProvider()
        self.assertEqual(provider.parse_folder_id("https://mock-drive.local/FOLDER1"), "FOLDER1")
        self.assertEqual(provider.parse_folder_id("FOLDER1/"), "FOLDER1")

    def test_list_files_finds_the_seeded_file(self):
        provider = MockDriveProvider()
        files = provider.list_files("FOLDER1")
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].name, "notes.txt")
        self.assertTrue(files[0].content_hash)

    def test_list_files_on_missing_folder_returns_empty(self):
        provider = MockDriveProvider()
        self.assertEqual(provider.list_files("NO_SUCH_FOLDER"), [])

    def test_download_file_returns_bytes(self):
        provider = MockDriveProvider()
        self.assertEqual(provider.download_file("FOLDER1", "notes.txt"), b"hello from drive")


class SyncCourseFolderTests(TestCase):
    """
    End-to-end pipeline test against a real temp "Drive" folder. llm's
    embedding/OCR stubs are expected to raise LLMNotConfiguredError here
    (no API key is configured anywhere in this project yet) — the
    assertions check that the pipeline handles that gracefully (CHUNKED,
    not FAILED) rather than faking an embedding to get a green test.
    """

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.settings_override = override_settings(MOCK_DRIVE_ROOT=str(self.tmp), DRIVE_PROVIDER="mock")
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)

        self.dept = Department.objects.create(code="CSE", name="Computer Science & Engineering")
        self.faculty = User.objects.create_user(
            username="f1", password="pw", role="faculty", department=self.dept
        )
        self.course = Course.objects.create(
            department=self.dept,
            owner=self.faculty,
            title="Data Structures",
            code="CSE327",
            drive_folder_link="https://mock-drive.local/CSE327",
        )
        self.folder_dir = self.tmp / "CSE327"
        self.folder_dir.mkdir()

    def test_sync_with_no_drive_link_fails_cleanly(self):
        course = Course.objects.create(
            department=self.dept, owner=self.faculty, title="No Link", code="CSE999"
        )
        result = sync_course_folder(course)
        self.assertTrue(result.error)
        folder = DriveFolder.objects.get(course=course)
        self.assertEqual(folder.sync_status, DriveFolder.Status.FAILED)

    def test_txt_file_reaches_chunked_and_stops_there_without_llm_key(self):
        (self.folder_dir / "notes.txt").write_text("Alpha bravo charlie delta echo foxtrot.")
        result = sync_course_folder(self.course)
        self.assertEqual(result.new, 1)
        self.assertEqual(result.failed, 0)

        source_file = SourceFile.objects.get(folder__course=self.course, name="notes.txt")
        self.assertEqual(source_file.status, SourceFile.Status.CHUNKED)
        self.assertIn("Embedding skipped", source_file.last_error)

        chunks = Chunk.objects.filter(source_file=source_file)
        self.assertEqual(chunks.count(), 1)
        self.assertIsNone(chunks.first().embedding)

        folder = DriveFolder.objects.get(course=self.course)
        self.assertEqual(folder.sync_status, DriveFolder.Status.PARTIAL)

    def test_image_file_stops_at_downloaded_pending_ocr(self):
        (self.folder_dir / "scan.png").write_bytes(
            bytes.fromhex("89504e470d0a1a0a0000000d49484452")  # minimal PNG header, never fully parsed
        )
        sync_course_folder(self.course)
        source_file = SourceFile.objects.get(folder__course=self.course, name="scan.png")
        self.assertEqual(source_file.status, SourceFile.Status.DOWNLOADED)
        self.assertIn("OCR skipped", source_file.last_error)
        self.assertEqual(Chunk.objects.filter(source_file=source_file).count(), 0)

    def test_unsupported_file_type_fails(self):
        (self.folder_dir / "slides.docx").write_text("not really a docx")
        result = sync_course_folder(self.course)
        self.assertEqual(result.failed, 1)
        source_file = SourceFile.objects.get(folder__course=self.course, name="slides.docx")
        self.assertEqual(source_file.status, SourceFile.Status.FAILED)
        self.assertIn("No native text-extraction path", source_file.last_error)

        folder = DriveFolder.objects.get(course=self.course)
        self.assertEqual(folder.sync_status, DriveFolder.Status.FAILED)

    def test_resync_with_unchanged_file_is_not_reprocessed(self):
        (self.folder_dir / "notes.txt").write_text("Alpha bravo charlie.")
        sync_course_folder(self.course)
        source_file = SourceFile.objects.get(folder__course=self.course, name="notes.txt")
        first_updated_at = source_file.updated_at

        # Unchanged content, but still stuck at CHUNKED (no LLM key) ->
        # this is the "retry embedding" case, not "skip": it SHOULD be
        # reprocessed, since it never finished the pipeline last time.
        result = sync_course_folder(self.course)
        self.assertEqual(result.retried, 1)
        self.assertEqual(result.unchanged, 0)
        source_file.refresh_from_db()
        self.assertGreaterEqual(source_file.updated_at, first_updated_at)

    def test_changed_file_content_supersedes_old_chunks(self):
        path = self.folder_dir / "notes.txt"
        path.write_text("Original content here for chunk one.")
        sync_course_folder(self.course)
        source_file = SourceFile.objects.get(folder__course=self.course, name="notes.txt")
        old_chunk_ids = set(Chunk.objects.filter(source_file=source_file).values_list("id", flat=True))
        self.assertTrue(old_chunk_ids)

        path.write_text("Completely different content for the retrain pass.")
        result = sync_course_folder(self.course)
        self.assertEqual(result.changed, 1)

        self.assertEqual(
            Chunk.objects.filter(id__in=old_chunk_ids, is_current=False).count(), len(old_chunk_ids)
        )
        new_current = Chunk.objects.filter(source_file=source_file, is_current=True)
        self.assertTrue(new_current.exists())
        self.assertNotIn(new_current.first().id, old_chunk_ids)

    @patch("ingestion.services.llm_generate_embedding")
    def test_embedding_configured_reaches_embedded_and_indexed(self, mock_embed):
        from llm.services import EmbeddingResult

        mock_embed.return_value = EmbeddingResult(vector=[0.0] * 1536, provider="openai", model="test")
        (self.folder_dir / "notes.txt").write_text("Some real course content to embed.")
        result = sync_course_folder(self.course)
        self.assertEqual(result.failed, 0)

        source_file = SourceFile.objects.get(folder__course=self.course, name="notes.txt")
        self.assertEqual(source_file.status, SourceFile.Status.EMBEDDED)
        self.assertEqual(source_file.last_error, "")

        chunk = Chunk.objects.get(source_file=source_file)
        self.assertIsNotNone(chunk.embedding)

        folder = DriveFolder.objects.get(course=self.course)
        self.assertEqual(folder.sync_status, DriveFolder.Status.INDEXED)


class FacultySourcesViewTests(TestCase):
    """FR-005 ownership scoping + the Sync Now button, same pattern as courses/tests.py."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.settings_override = override_settings(MOCK_DRIVE_ROOT=str(self.tmp), DRIVE_PROVIDER="mock")
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)

        self.dept = Department.objects.create(code="CSE", name="Computer Science & Engineering")
        self.f1 = User.objects.create_user(username="f1", password="pw", role="faculty", department=self.dept)
        self.f2 = User.objects.create_user(username="f2", password="pw", role="faculty", department=self.dept)
        self.course = Course.objects.create(
            department=self.dept,
            owner=self.f1,
            title="Data Structures",
            code="CSE327",
            drive_folder_link="https://mock-drive.local/CSE327",
        )
        (self.tmp / "CSE327").mkdir()
        (self.tmp / "CSE327" / "notes.txt").write_text("content")

    def test_owner_can_view_sources_page(self):
        self.client.force_login(self.f1)
        resp = self.client.get(f"/faculty/courses/{self.course.pk}/sources/")
        self.assertEqual(resp.status_code, 200)

    def test_non_owner_cannot_view_sources_page(self):
        self.client.force_login(self.f2)
        resp = self.client.get(f"/faculty/courses/{self.course.pk}/sources/")
        self.assertEqual(resp.status_code, 404)

    def test_sync_now_runs_pipeline_and_redirects(self):
        self.client.force_login(self.f1)
        resp = self.client.post(f"/faculty/courses/{self.course.pk}/sources/sync/")
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(SourceFile.objects.filter(folder__course=self.course, name="notes.txt").exists())

    def test_non_owner_cannot_trigger_sync(self):
        self.client.force_login(self.f2)
        resp = self.client.post(f"/faculty/courses/{self.course.pk}/sources/sync/")
        self.assertEqual(resp.status_code, 404)
        self.assertFalse(DriveFolder.objects.filter(course=self.course).exists())


class DriveWebhookViewTests(TestCase):
    def setUp(self):
        self.dept = Department.objects.create(code="CSE", name="Computer Science & Engineering")
        self.faculty = User.objects.create_user(
            username="f1", password="pw", role="faculty", department=self.dept
        )
        self.course = Course.objects.create(
            department=self.dept,
            owner=self.faculty,
            title="Data Structures",
            code="CSE327",
            drive_folder_link="https://mock-drive.local/CSE327",
        )
        self.folder = DriveFolder.objects.create(course=self.course)

    @override_settings(DRIVE_WEBHOOK_TOKEN="")
    def test_webhook_disabled_without_a_configured_token(self):
        resp = self.client.post(
            "/api/ingestion/drive-webhook/", {"course_id": self.course.pk}, content_type="application/json"
        )
        self.assertEqual(resp.status_code, 403)

    @override_settings(DRIVE_WEBHOOK_TOKEN="secret123")
    def test_webhook_rejects_wrong_token(self):
        resp = self.client.post(
            "/api/ingestion/drive-webhook/",
            {"course_id": self.course.pk, "token": "wrong"},
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 403)

    @override_settings(DRIVE_WEBHOOK_TOKEN="secret123")
    @patch("ingestion.views.sync_course_folder_task")
    def test_webhook_queues_sync_for_known_course(self, mock_task):
        resp = self.client.post(
            "/api/ingestion/drive-webhook/",
            {"course_id": self.course.pk, "token": "secret123"},
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 202)
        mock_task.delay.assert_called_once_with(self.course.pk)

    @override_settings(DRIVE_WEBHOOK_TOKEN="secret123")
    def test_webhook_404s_for_unknown_course(self):
        resp = self.client.post(
            "/api/ingestion/drive-webhook/",
            {"course_id": 999999, "token": "secret123"},
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 404)


class GoogleDriveProviderSecretsWiringTests(TestCase):
    """
    GoogleDriveProvider.__init__ reads GOOGLE_SERVICE_ACCOUNT_JSON_PATH via
    portal.secrets.get_secret (Admin Secrets screen, DB-first-then-env),
    not settings directly — the one real consumer of that lookup.
    """

    @override_settings(GOOGLE_SERVICE_ACCOUNT_JSON_PATH="")
    def test_raises_when_neither_env_nor_db_has_a_value(self):
        with self.assertRaises(DriveNotConfiguredError):
            GoogleDriveProvider()

    @override_settings(GOOGLE_SERVICE_ACCOUNT_JSON_PATH="/env/service-account.json")
    def test_falls_back_to_the_env_setting_when_nothing_is_in_the_db(self):
        provider = GoogleDriveProvider()
        self.assertEqual(provider.service_account_path, "/env/service-account.json")

    @override_settings(
        GOOGLE_SERVICE_ACCOUNT_JSON_PATH="/env/service-account.json",
        SECRETS_ENCRYPTION_KEY=Fernet.generate_key().decode(),
    )
    def test_admin_uploaded_value_wins_over_the_env_setting(self):
        set_secret("GOOGLE_SERVICE_ACCOUNT_JSON_PATH", "/db/service-account.json")
        provider = GoogleDriveProvider()
        self.assertEqual(provider.service_account_path, "/db/service-account.json")
