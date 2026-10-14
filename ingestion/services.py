"""
The ingestion pipeline itself (Chatbot Spec §2's 6 stages):

  change detection -> download -> OCR/text extraction -> chunking
  -> embedding -> pgvector storage, with Indexed/Partial/Failed status.

`sync_course_folder(course)` is the entry point — called synchronously by
the Faculty "Sync Now" button, and wrapped by a Celery task for the real
async/polling/webhook paths (tasks.py). It is provider-agnostic: it asks
`providers.get_drive_provider()` for whichever provider is configured and
never imports Mock/GoogleDriveProvider itself.

Embedding (and OCR, for image files) calls through to the `llm` app's
gateway, which is still a Week 2 stub pending a real API key (see
llm/services.py). That is treated as an expected, visible pipeline state
here — not a bug: a file can legitimately reach CHUNKED and stop there
with last_error explaining why, rather than being marked FAILED. Once a
key is configured, re-running sync picks up exactly where each file left
off (see `_needs_processing` below) without needing to touch Drive again.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.utils import timezone

from courses.models import Course
from llm.services import LLMNotConfiguredError
from llm.services import analyze_image as llm_analyze_image
from llm.services import generate_embedding as llm_generate_embedding

from .chunking import chunk_text
from .extraction import UnsupportedFileTypeError, extract_text_from_bytes
from .models import Chunk, DriveFolder, SourceFile
from .providers import DriveFileMeta, DriveNotConfiguredError, DriveProvider, get_drive_provider


@dataclass
class FileResult:
    status: str
    error: str = ""


@dataclass
class SyncResult:
    new: int = 0
    changed: int = 0
    retried: int = 0
    unchanged: int = 0
    failed: int = 0
    error: str = ""

    @property
    def total_processed(self) -> int:
        return self.new + self.changed + self.retried


def _needs_processing(source_file: SourceFile | None, remote: DriveFileMeta) -> tuple[bool, bool]:
    """
    Returns (needs_processing, content_changed).

    A file needs (re)processing if it's new, its content changed since
    the last sync, or it never finished the pipeline last time (e.g. it's
    stuck at CHUNKED waiting on an LLM key that may since have arrived).
    Only a file that is unchanged *and* already EMBEDDED is skipped —
    that's the actual "change detection" saving: real course material
    rarely changes file-to-file, so most syncs after the first should
    touch nothing.
    """
    if source_file is None:
        return True, False
    content_changed = source_file.content_hash != remote.content_hash
    if not content_changed and source_file.status == SourceFile.Status.EMBEDDED:
        return False, False
    return True, content_changed


def process_source_file(
    source_file: SourceFile, provider: DriveProvider, folder_id: str, *, supersede: bool = False
) -> FileResult:
    """Runs stages 2-5 (download -> extract/OCR -> chunk -> embed) for one file."""
    try:
        raw = provider.download_file(folder_id, source_file.external_file_id)
    except Exception as exc:  # noqa: BLE001 — any download failure is a FAILED file, not a crash
        source_file.status = SourceFile.Status.FAILED
        source_file.last_error = f"Download failed: {exc}"
        source_file.save(update_fields=["status", "last_error", "updated_at"])
        return FileResult(status=source_file.status, error=source_file.last_error)

    source_file.status = SourceFile.Status.DOWNLOADED
    source_file.last_error = ""
    source_file.save(update_fields=["status", "last_error", "updated_at"])

    if source_file.mime_type.startswith("image/"):
        try:
            vision = llm_analyze_image(
                source_file.name, instruction="Transcribe all text, including handwriting, verbatim."
            )
        except LLMNotConfiguredError as exc:
            source_file.last_error = f"OCR skipped: {exc}"
            source_file.save(update_fields=["last_error", "updated_at"])
            return FileResult(status=source_file.status, error=source_file.last_error)
        text = vision.text
    else:
        try:
            text = extract_text_from_bytes(raw, source_file.mime_type, source_file.name)
        except UnsupportedFileTypeError as exc:
            source_file.status = SourceFile.Status.FAILED
            source_file.last_error = str(exc)
            source_file.save(update_fields=["status", "last_error", "updated_at"])
            return FileResult(status=source_file.status, error=source_file.last_error)

    source_file.status = SourceFile.Status.EXTRACTED
    source_file.save(update_fields=["status", "updated_at"])

    pieces = chunk_text(text)
    if supersede:
        source_file.chunks.filter(is_current=True).update(is_current=False)
    Chunk.objects.bulk_create(
        [
            Chunk(source_file=source_file, course=source_file.folder.course, chunk_index=i, text=piece)
            for i, piece in enumerate(pieces)
        ]
    )
    source_file.status = SourceFile.Status.CHUNKED
    source_file.save(update_fields=["status", "updated_at"])

    embedding_blocked = False
    for chunk in source_file.chunks.filter(is_current=True, embedding__isnull=True).order_by("chunk_index"):
        try:
            result = llm_generate_embedding(chunk.text)
        except LLMNotConfiguredError as exc:
            source_file.last_error = f"Embedding skipped: {exc}"
            embedding_blocked = True
            break
        chunk.embedding = result.vector
        chunk.save(update_fields=["embedding"])

    if not embedding_blocked:
        source_file.status = SourceFile.Status.EMBEDDED
        source_file.last_error = ""
    source_file.save(update_fields=["status", "last_error", "updated_at"])
    return FileResult(status=source_file.status, error=source_file.last_error)


def _compute_folder_status(folder: DriveFolder) -> str:
    statuses = list(folder.source_files.values_list("status", flat=True))
    if not statuses:
        return DriveFolder.Status.PENDING
    if any(s == SourceFile.Status.FAILED for s in statuses):
        return DriveFolder.Status.FAILED
    if all(s == SourceFile.Status.EMBEDDED for s in statuses):
        return DriveFolder.Status.INDEXED
    return DriveFolder.Status.PARTIAL


def sync_course_folder(course: Course) -> SyncResult:
    """
    Full sync for one course's Drive folder: stage 1 (change detection via
    listing + content_hash comparison) followed by stages 2-5 for every
    file that needs them. Idempotent and safe to call repeatedly — e.g.
    from the Faculty "Sync Now" button, the Celery Beat poll, or a Drive
    webhook delivery.
    """
    folder, _ = DriveFolder.objects.get_or_create(course=course)

    if not course.drive_folder_link:
        folder.sync_status = DriveFolder.Status.FAILED
        folder.last_error = "This course has no Drive folder link set."
        folder.last_checked_at = timezone.now()
        folder.save()
        return SyncResult(error=folder.last_error)

    provider = get_drive_provider()
    folder.sync_status = DriveFolder.Status.SYNCING
    folder.save(update_fields=["sync_status", "updated_at"])

    try:
        folder_id = provider.parse_folder_id(course.drive_folder_link)
        folder.external_folder_id = folder_id
        remote_files = provider.list_files(folder_id)
    except DriveNotConfiguredError as exc:
        folder.sync_status = DriveFolder.Status.FAILED
        folder.last_error = str(exc)
        folder.last_checked_at = timezone.now()
        folder.save()
        return SyncResult(error=str(exc))

    result = SyncResult()
    for remote in remote_files:
        source_file = folder.source_files.filter(external_file_id=remote.file_id).first()
        needs_processing, content_changed = _needs_processing(source_file, remote)

        if source_file is None:
            source_file = SourceFile(folder=folder, external_file_id=remote.file_id)
            is_new = True
        else:
            source_file.folder = folder  # reuse the in-memory folder — avoids a refetch below
            is_new = False

        if not needs_processing:
            result.unchanged += 1
            continue

        source_file.name = remote.name
        source_file.mime_type = remote.mime_type
        source_file.drive_modified_time = remote.modified_time
        source_file.content_hash = remote.content_hash
        source_file.save()

        process_source_file(source_file, provider, folder_id, supersede=content_changed)

        if is_new:
            result.new += 1
        elif content_changed:
            result.changed += 1
        else:
            result.retried += 1
        if source_file.status == SourceFile.Status.FAILED:
            result.failed += 1

    folder.last_synced_at = timezone.now()
    folder.last_checked_at = timezone.now()
    folder.sync_status = _compute_folder_status(folder)
    if folder.sync_status == DriveFolder.Status.FAILED:
        folder.last_error = f"{result.failed} file(s) failed to process — see the file list for details."
    else:
        folder.last_error = ""
    folder.save()
    return result
