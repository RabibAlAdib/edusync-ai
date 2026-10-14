"""
Native text extraction for typed files (stage 3 of 6, non-image half).

Images go through llm.analyze_image() (vision OCR) instead — see
services.process_source_file. This module only handles file types whose
text can be pulled out directly, no AI call involved: .txt and .pdf.
"""

from __future__ import annotations

import io


class UnsupportedFileTypeError(ValueError):
    """Raised when a file's type has no native-text-extraction path."""


def extract_text_from_bytes(raw: bytes, mime_type: str, name: str) -> str:
    if mime_type == "text/plain" or name.lower().endswith(".txt"):
        return raw.decode("utf-8", errors="replace")

    if mime_type == "application/pdf" or name.lower().endswith(".pdf"):
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(raw))
        pages = [page.extract_text() or "" for page in reader.pages]
        return "\n\n".join(pages)

    raise UnsupportedFileTypeError(
        f"No native text-extraction path for {name!r} (mime type: {mime_type or 'unknown'})."
    )
