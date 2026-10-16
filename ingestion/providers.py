"""
Drive provider abstraction (Week 4).

Nothing in services.py/tasks.py/views.py talks to "Google Drive" or "the
local disk" directly — they call whichever DriveProvider
`get_drive_provider()` returns, exactly the pattern llm/services.py uses
for LLM providers. Today that's MockDriveProvider (DRIVE_PROVIDER=mock,
the default): it treats a local folder tree as "Drive" so the entire
pipeline downstream — change detection, extraction, chunking, the
webhook, the Faculty Sources screen — is real and testable without a
Google Cloud service account. GoogleDriveProvider is the real
implementation's shape; it raises DriveNotConfiguredError (mirroring
llm.services.LLMNotConfiguredError) until GOOGLE_SERVICE_ACCOUNT_JSON_PATH
points at a real credentials file. Swapping DRIVE_PROVIDER=google in
.env, with the service account in place, is the only change ingestion
needs once Manual Research Guide §7.1 is done.
"""

from __future__ import annotations

import hashlib
import mimetypes
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings


class DriveNotConfiguredError(RuntimeError):
    """Raised by the real Google Drive provider until a service account is configured."""


class DriveFileNotFoundError(RuntimeError):
    """Raised when a provider can't find a file/folder it was asked for."""


@dataclass(frozen=True)
class DriveFileMeta:
    file_id: str
    name: str
    mime_type: str
    modified_time: datetime | None
    content_hash: str


class DriveProvider:
    """Interface every provider implements. See module docstring."""

    def parse_folder_id(self, folder_link: str) -> str:
        raise NotImplementedError

    def list_files(self, folder_id: str) -> list[DriveFileMeta]:
        raise NotImplementedError

    def download_file(self, folder_id: str, file_id: str) -> bytes:
        raise NotImplementedError


class MockDriveProvider(DriveProvider):
    """
    Local-filesystem stand-in for the Drive API. `settings.MOCK_DRIVE_ROOT
    /<folder_id>/` is the "Drive folder"; every regular file directly
    inside it is a "file in Drive". `parse_folder_id` takes the last
    non-empty path segment of whatever link the Faculty pasted into
    Course.drive_folder_link, so e.g. both
    "https://mock-drive.local/CSE327" and a bare "CSE327" resolve to the
    same local directory — convenient for a demo course, and structurally
    the same job the real parser does on a `.../folders/<id>` Drive URL.
    """

    def parse_folder_id(self, folder_link: str) -> str:
        folder_id = folder_link.rstrip("/").split("/")[-1]
        if not folder_id:
            raise DriveFileNotFoundError(f"Could not parse a folder id from {folder_link!r}.")
        return folder_id

    def _root(self, folder_id: str) -> Path:
        return Path(settings.MOCK_DRIVE_ROOT) / folder_id

    def list_files(self, folder_id: str) -> list[DriveFileMeta]:
        root = self._root(folder_id)
        if not root.is_dir():
            return []
        files = []
        for path in sorted(root.iterdir()):
            if not path.is_file():
                continue
            raw = path.read_bytes()
            mime_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            files.append(
                DriveFileMeta(
                    file_id=path.name,
                    name=path.name,
                    mime_type=mime_type,
                    modified_time=datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc),
                    content_hash=hashlib.sha256(raw).hexdigest(),
                )
            )
        return files

    def download_file(self, folder_id: str, file_id: str) -> bytes:
        path = self._root(folder_id) / file_id
        if not path.is_file():
            raise DriveFileNotFoundError(f"No such mock file: {folder_id}/{file_id}")
        return path.read_bytes()


class GoogleDriveProvider(DriveProvider):
    """
    Real implementation's shape. Every method raises DriveNotConfiguredError
    until GOOGLE_SERVICE_ACCOUNT_JSON_PATH is set to a real service-account
    JSON key (Manual Research & Data Collection Guide §7.1) — same pattern
    as llm.services' provider stubs. Implementing the method bodies against
    google-api-python-client is the one piece of Week 4 that genuinely
    cannot be built without that credential.
    """

    def __init__(self) -> None:
        # Imported lazily (not at module level) to avoid a hard import-time
        # dependency from ingestion/ on portal/ — this is the one real
        # consumer of portal.secrets.get_secret's DB-first-then-env-fallback
        # lookup: an Admin-uploaded value wins if set, else this falls
        # through to the GOOGLE_SERVICE_ACCOUNT_JSON_PATH already read into
        # settings at startup, so nothing changes for anyone not using the
        # Secrets screen.
        from portal.secrets import get_secret

        self.service_account_path = get_secret(
            "GOOGLE_SERVICE_ACCOUNT_JSON_PATH", settings.GOOGLE_SERVICE_ACCOUNT_JSON_PATH
        )
        if not self.service_account_path:
            raise DriveNotConfiguredError(
                "GoogleDriveProvider needs GOOGLE_SERVICE_ACCOUNT_JSON_PATH set to a real "
                "Google Cloud service-account key (Manual Research & Data Collection Guide "
                "§7.1) — either in .env or via the Admin Secrets screen. Set "
                "DRIVE_PROVIDER=mock to keep developing against the local mock_drive_data/ "
                "tree until that's available."
            )

    def parse_folder_id(self, folder_link: str) -> str:
        raise DriveNotConfiguredError("GoogleDriveProvider is not wired yet — see __init__.")

    def list_files(self, folder_id: str) -> list[DriveFileMeta]:
        raise DriveNotConfiguredError("GoogleDriveProvider is not wired yet — see __init__.")

    def download_file(self, folder_id: str, file_id: str) -> bytes:
        raise DriveNotConfiguredError("GoogleDriveProvider is not wired yet — see __init__.")


def get_drive_provider() -> DriveProvider:
    name = settings.DRIVE_PROVIDER
    if name == "mock":
        return MockDriveProvider()
    if name == "google":
        return GoogleDriveProvider()
    raise ValueError(f"Unknown DRIVE_PROVIDER setting: {name!r}")
