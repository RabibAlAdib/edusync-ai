"""
Encrypted secrets store backing the Admin "Secrets" screen.

Problem this solves: Rabib asked for a way to push API keys onto the
server without hand-editing a plaintext .env file there, so they're not
sitting in the clear on disk (or visible to anyone who can read the
server's filesystem or a `cat .env`).

What it does NOT (and architecturally cannot) solve: Django reads
DJANGO_SECRET_KEY, the Postgres credentials, and REDIS_URL while it is
still *starting up* — before it has a database connection to query at
all. A value stored in this table can only be read once Django is
already running and the DB is reachable, so those three, plus this
module's own SECRETS_ENCRYPTION_KEY (the key that unlocks everything
else — it can't be stored behind its own lock), can only ever live in
the server's real .env. See the API Keys Guide (section headers marked
"[BOOTSTRAP — .env ONLY]") for the full reasoning. SECRETS_ALLOWLIST
below is exactly the remaining set: values nothing reads until a
request or background task is already executing, so DB-first-then-env
lookup at call time is safe.

Usage: call sites that currently read `settings.OPENAI_API_KEY` etc.
directly should switch to `get_secret("OPENAI_API_KEY",
settings.OPENAI_API_KEY)` instead — DB value wins if an Admin has set
one, otherwise it falls through to whatever's in the real .env, so nothing
breaks for anyone not using this screen.
"""

from __future__ import annotations

from django.conf import settings
from django.db import Error as DjangoDBError

from .models import AppSecret

try:
    from cryptography.fernet import Fernet, InvalidToken
except ImportError:  # pragma: no cover - cryptography is a hard requirement
    Fernet = None
    InvalidToken = Exception

# The only .env variable names this screen may set. Deliberately a
# strict subset of .env.example — see the module docstring for why.
SECRETS_ALLOWLIST = frozenset(
    {
        "OPENAI_API_KEY",
        "GOOGLE_GEMINI_API_KEY",
        "LLM_DEFAULT_PROVIDER",
        "GOOGLE_SERVICE_ACCOUNT_JSON_PATH",
        "DRIVE_WEBHOOK_TOKEN",
    }
)


class SecretsEncryptionNotConfiguredError(RuntimeError):
    """Raised when SECRETS_ENCRYPTION_KEY isn't set on this server yet."""


def _fernet() -> "Fernet":
    key = getattr(settings, "SECRETS_ENCRYPTION_KEY", "")
    if not key:
        raise SecretsEncryptionNotConfiguredError(
            "SECRETS_ENCRYPTION_KEY is not set on this server — generate one "
            "(API Keys Guide, section 8) and add it to .env first."
        )
    return Fernet(key.encode() if isinstance(key, str) else key)


def set_secret(name: str, value: str, *, updated_by=None) -> None:
    if name not in SECRETS_ALLOWLIST:
        raise ValueError(f"{name!r} is not a recognized secret name.")
    token = _fernet().encrypt(value.encode()).decode()
    AppSecret.objects.update_or_create(
        name=name, defaults={"encrypted_value": token, "updated_by": updated_by}
    )


def get_secret(name: str, default: str = "") -> str:
    """
    The Admin-uploaded value for `name` if one has been set and this
    server's encryption key can decrypt it; otherwise `default` (callers
    pass their existing settings.X value, so behavior is unchanged for
    anyone who hasn't used the Secrets screen).
    """
    try:
        record = AppSecret.objects.filter(name=name).first()
    except DjangoDBError:
        # DB unreachable, or this table doesn't exist yet (e.g. mid-deploy
        # before migrate has run) — never let a secrets lookup be the
        # reason a request 500s; just fall through to the env default.
        record = None

    if record is None:
        return default

    try:
        return _fernet().decrypt(record.encrypted_value.encode()).decode()
    except (InvalidToken, SecretsEncryptionNotConfiguredError):
        # Wrong/rotated/missing encryption key — same reasoning as above.
        return default
