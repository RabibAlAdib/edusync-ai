"""
accounts/validators.py — shared file-upload validators (Week 11 security
pass). Every user-facing FileField/ImageField in the project previously had
no server-side size or extension check at all — a size cap only existed
implicitly at the Django/web-server request-body level (and not even that,
since DATA_UPLOAD_MAX_MEMORY_SIZE/FILE_UPLOAD_MAX_MEMORY_SIZE were never
set — see config/settings/base.py). A student or faculty account could
have uploaded an arbitrarily large file, or one with a misleading
extension, to any of: chat.Message.attachment (homework/exam-paper
images or PDFs), chat.SolutionFormat.image, scheduler.ExamConstraint.
historical_dataset_file, scheduler.HistoricalDataset.file. `accounts` sits
first in LOCAL_APPS' dependency order, so every other app can import from
here without creating a reverse dependency.

These are deliberately permissive extension allowlists, not a full
content-sniffing/antivirus layer — that's out of scope for a solo
12-week student project — but they close the two cheapest attacks: an
unbounded upload size, and an obviously-wrong file type.
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator

MAX_UPLOAD_SIZE_BYTES = 15 * 1024 * 1024  # 15 MB


def validate_file_size(value) -> None:
    size = getattr(value, "size", None)
    if size is not None and size > MAX_UPLOAD_SIZE_BYTES:
        raise ValidationError(
            f"File too large ({size / (1024 * 1024):.1f} MB) — the limit is "
            f"{MAX_UPLOAD_SIZE_BYTES // (1024 * 1024)} MB."
        )


# Homework/exam-paper attachments (chat.Message.attachment) — a photo of
# handwritten work, or a scanned PDF.
homework_attachment_validators = [
    validate_file_size,
    FileExtensionValidator(allowed_extensions=["png", "jpg", "jpeg", "pdf"]),
]

# Faculty-uploaded solved-example images (chat.SolutionFormat.image).
image_upload_validators = [
    validate_file_size,
    FileExtensionValidator(allowed_extensions=["png", "jpg", "jpeg"]),
]

# Historical scheduling datasets (scheduler.ExamConstraint.
# historical_dataset_file, scheduler.HistoricalDataset.file) — past
# routines/results, typically exported as a spreadsheet or CSV.
dataset_upload_validators = [
    validate_file_size,
    FileExtensionValidator(allowed_extensions=["csv", "xlsx", "xls", "json"]),
]
