"""
ingestion — the Drive knowledge-base pipeline (Week 4; Chatbot Spec §2,
FR-006..FR-013).

Three models mirror the spec's 6-stage pipeline (change detection ->
download -> OCR/text extraction -> chunking -> embedding -> pgvector
storage):

- DriveFolder: one per Course (FR-006's "one main Drive folder"),
  tracking the folder-level sync state.
- SourceFile: one per file Drive reports inside that folder. `content_hash`
  is what powers change detection — unchanged files are skipped on resync.
- Chunk: the actual RAG-retrievable unit. `course` is denormalized onto
  Chunk (rather than reached only via source_file -> folder -> course) so
  the chat app's per-course pgvector similarity search (Week 6) is a
  single filtered query, not a three-table join on every question asked.
  `is_current=False` chunks are not deleted on retrain — FR-0xx's
  "chunk-superseding versioning" keeps the previous version queryable
  until the new one has been exercised (Chatbot Spec §2).
"""

from __future__ import annotations

from django.conf import settings
from django.db import models
from pgvector.django import VectorField

from courses.models import Course


class DriveFolder(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending first sync"
        SYNCING = "syncing", "Syncing"
        INDEXED = "indexed", "Indexed"
        PARTIAL = "partial", "Partially indexed"
        FAILED = "failed", "Failed"

    course = models.OneToOneField(Course, on_delete=models.CASCADE, related_name="drive_folder")
    external_folder_id = models.CharField(max_length=255, blank=True)
    sync_status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)

    # Set once a real Drive push-notification channel is registered
    # (Week 4 architecture, not reachable until a service account exists).
    webhook_channel_id = models.CharField(max_length=255, blank=True)
    webhook_expires_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"DriveFolder({self.course.code})"


class SourceFile(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        DOWNLOADED = "downloaded", "Downloaded"
        EXTRACTED = "extracted", "Text extracted"
        CHUNKED = "chunked", "Chunked"
        EMBEDDED = "embedded", "Embedded"
        FAILED = "failed", "Failed"

    folder = models.ForeignKey(DriveFolder, on_delete=models.CASCADE, related_name="source_files")
    external_file_id = models.CharField(max_length=255)
    name = models.CharField(max_length=500)
    mime_type = models.CharField(max_length=255, blank=True)
    drive_modified_time = models.DateTimeField(null=True, blank=True)
    content_hash = models.CharField(
        max_length=64, blank=True, help_text="sha256 of the file's bytes — change detection."
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    last_error = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["folder", "external_file_id"], name="unique_file_per_folder")
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.get_status_display()})"


class Chunk(models.Model):
    source_file = models.ForeignKey(SourceFile, on_delete=models.CASCADE, related_name="chunks")
    # Denormalized for the RAG retrieval path (Chat app, Week 6) — see
    # module docstring.
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="chunks")
    chunk_index = models.PositiveIntegerField()
    text = models.TextField()
    embedding = VectorField(dimensions=settings.EMBEDDING_DIMENSIONS, null=True, blank=True)
    is_current = models.BooleanField(
        default=True, help_text="False once superseded by a retrain of a changed source file."
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["source_file_id", "chunk_index"]
        indexes = [models.Index(fields=["course", "is_current"])]

    def __str__(self) -> str:
        return f"Chunk {self.chunk_index} of {self.source_file.name}"
