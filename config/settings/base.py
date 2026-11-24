"""
Base settings shared by every environment (dev, prod).

Per the SRS (§5.4 item 7) and Custom Instruction.md: single Django application,
Django templates + HTMX for the UI, DRF only for the handful of genuine JSON
endpoints, PostgreSQL + pgvector, Redis + Celery for background jobs. No
separate frontend, no FastAPI, no JWT auth (Django session auth + CSRF).

Values that differ per environment, or that are secrets, are read from the
environment (see .env.example) — never hardcoded here.
"""

import os
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

from dotenv import load_dotenv

# config/settings/base.py -> config/settings -> config -> repo root
BASE_DIR = Path(__file__).resolve().parent.parent.parent

load_dotenv(BASE_DIR / ".env")

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")

DEBUG = False

ALLOWED_HOSTS: list[str] = []


# ------------------------------------------------------------------
# Applications
# ------------------------------------------------------------------
# Dependency order per the Development Implementation Plan §3:
# accounts -> courses -> llm -> ingestion -> chat -> evaluation ->
# analytics -> scheduler -> notifications -> portal
DJANGO_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]

THIRD_PARTY_APPS = [
    "rest_framework",
    "django_celery_beat",
    "django_celery_results",
    "allauth",
    "allauth.account",
    "allauth.socialaccount",
    "allauth.socialaccount.providers.google",
]

LOCAL_APPS = [
    "accounts",
    "courses",
    "university_data",
    "llm",
    "ingestion",
    "chat",
    "evaluation",
    "analytics",
    "scheduler",
    "notifications",
    "portal",
]

INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "allauth.account.middleware.AccountMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "notifications.context_processors.notifications",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"


# ------------------------------------------------------------------
# Database — PostgreSQL + pgvector (SRS Appendix B.1 / B.4)
# ------------------------------------------------------------------
database_url = os.environ.get("POSTGRES_DB_URL")
if database_url:
    parsed_url = urlsplit(database_url)
    if parsed_url.scheme not in {"postgres", "postgresql"} or not parsed_url.hostname or not parsed_url.path:
        raise ValueError("POSTGRES_DB_URL must be a valid PostgreSQL connection URL.")

    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": unquote(parsed_url.path.lstrip("/")),
            "USER": unquote(parsed_url.username or ""),
            "PASSWORD": unquote(parsed_url.password or ""),
            "HOST": parsed_url.hostname,
            "PORT": str(parsed_url.port or 5432),
            "OPTIONS": dict(parse_qsl(parsed_url.query)),
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ.get("POSTGRES_DB", "edusync"),
            "USER": os.environ.get("POSTGRES_USER", "edusync"),
            "PASSWORD": os.environ.get("POSTGRES_PASSWORD", ""),
            "HOST": os.environ.get("POSTGRES_HOST", "localhost"),
            "PORT": os.environ.get("POSTGRES_PORT", "5432"),
        }
    }

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


# ------------------------------------------------------------------
# Auth — Django session auth + CSRF, no JWT (SRS §5.4 item 7, FR-003)
# ------------------------------------------------------------------
# Set here, before the first `migrate` is ever run against any database
# (Dev Implementation Plan, Week 2) — switching AUTH_USER_MODEL after real
# migration history exists is a painful Django database reset.
AUTH_USER_MODEL = "accounts.User"

AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
]

SITE_ID = 1

LOGIN_URL = "/accounts/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]


# ------------------------------------------------------------------
# DRF — only for the handful of genuine JSON endpoints
# (Drive webhook receiver, HTMX/JS-consumed endpoints, scheduler status poll)
# ------------------------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
}


# ------------------------------------------------------------------
# Celery + Redis — background jobs (Drive sync, extraction, embedding,
# homework evaluation, OR-Tools solver runs)
# ------------------------------------------------------------------
REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")

# A real cache backend (Week 11) — previously unset, so CELERY_CACHE_BACKEND
# below silently fell back to Django's per-process LocMemCache, which
# isn't shared across gunicorn/uWSGI workers and is useless for anything
# that needs a single shared counter across requests, such as the chat/SSE
# rate limiting in chat/throttling.py. Uses DB 1 — CELERY_BROKER_URL above
# uses DB 0 — so cache keys and Celery's broker traffic never collide.
CACHES = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": os.environ.get("REDIS_CACHE_URL", REDIS_URL.rsplit("/", 1)[0] + "/1"),
        "OPTIONS": {"CLIENT_CLASS": "django_redis.client.DefaultClient"},
    }
}

CELERY_BROKER_URL = REDIS_URL
CELERY_RESULT_BACKEND = "django-db"
CELERY_CACHE_BACKEND = "django-cache"
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = "UTC"
CELERY_BEAT_SCHEDULER = "django_celery_beat.schedulers:DatabaseScheduler"
# Overridden to True only in tests that need .delay() to run in-process.
CELERY_TASK_ALWAYS_EAGER = False


# ------------------------------------------------------------------
# Internationalization
# ------------------------------------------------------------------
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True


# ------------------------------------------------------------------
# Static & media files
# ------------------------------------------------------------------
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

# Week 11 security pass: these were never set, so Django's own defaults
# (2.5 MB in-memory threshold, but no hard upload-size cap at all) applied
# — meaning request.FILES had no real ceiling before accounts.validators'
# per-field checks ever ran. 20 MB covers the largest real upload
# (accounts.validators.MAX_UPLOAD_SIZE_BYTES = 15 MB) plus form overhead,
# without being large enough to be a meaningful DoS vector on its own.
DATA_UPLOAD_MAX_MEMORY_SIZE = 20 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 20 * 1024 * 1024


# ------------------------------------------------------------------
# LLM / AI provider layer (wrapped by the llm/ app — see SRS §5.4,
# Chatbot Spec §7). Values read here only; the llm/ app owns the
# provider-swap logic.
# ------------------------------------------------------------------
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
GOOGLE_GEMINI_API_KEY = os.environ.get("GOOGLE_GEMINI_API_KEY", "")
LLM_DEFAULT_PROVIDER = os.environ.get("LLM_DEFAULT_PROVIDER", "openai")


# ------------------------------------------------------------------
# Google Drive integration (service account) — ingestion/ app
# ------------------------------------------------------------------
GOOGLE_SERVICE_ACCOUNT_JSON_PATH = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON_PATH", "")

# Google OAuth client for django-allauth (Appendix C open item #1)
GOOGLE_OAUTH_CLIENT_ID = os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "")
GOOGLE_OAUTH_CLIENT_SECRET = os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET", "")

# ------------------------------------------------------------------
# ingestion/ app — Drive sync pipeline (Week 4)
# ------------------------------------------------------------------
# "mock" (default) drives the whole pipeline — change detection, download,
# extraction, chunking — against a local folder tree instead of the real
# Drive API, so ingestion/providers.py's MockDriveProvider can be built and
# tested today. Set DRIVE_PROVIDER=google once GOOGLE_SERVICE_ACCOUNT_JSON_PATH
# is real; nothing above ingestion/providers.py needs to change.
DRIVE_PROVIDER = os.environ.get("DRIVE_PROVIDER", "mock")
MOCK_DRIVE_ROOT = os.environ.get("MOCK_DRIVE_ROOT", str(BASE_DIR / "mock_drive_data"))

# Shared secret the real Drive push-notification channel would echo back
# as the X-Goog-Channel-Token header. No default — a webhook token with a
# hardcoded fallback is a secret checked into git, so this is "" (and the
# endpoint refuses every request) until a real value is set in .env.
DRIVE_WEBHOOK_TOKEN = os.environ.get("DRIVE_WEBHOOK_TOKEN", "")

# pgvector column width. 1536 matches OpenAI text-embedding-3-small, the
# default LLM_DEFAULT_PROVIDER above; update together if that changes
# (Gemini's embedding-001 is 768-dim).
EMBEDDING_DIMENSIONS = int(os.environ.get("EMBEDDING_DIMENSIONS", "1536"))

# ------------------------------------------------------------------
# portal/ app — Admin "Secrets" screen (encrypted .env-upload)
# ------------------------------------------------------------------
# The master key for portal.secrets' Fernet encryption. This is itself a
# bootstrap secret — it cannot live in the database it unlocks — so it
# has no insecure dev fallback like SECRET_KEY does: an unset key simply
# means the Secrets screen refuses to save anything, rather than
# silently encrypting with a guessable default. Generate with:
#   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
SECRETS_ENCRYPTION_KEY = os.environ.get("SECRETS_ENCRYPTION_KEY", "")
