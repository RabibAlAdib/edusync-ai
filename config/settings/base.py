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
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"


# ------------------------------------------------------------------
# Database — PostgreSQL + pgvector (SRS Appendix B.1 / B.4)
# ------------------------------------------------------------------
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
# AUTH_USER_MODEL intentionally left at Django's default (auth.User) for
# Task 1 — the scaffold has no models yet. Task 2 (accounts app: custom
# User with a role field for Admin/Faculty/Student) must set
# AUTH_USER_MODEL = "accounts.User" here BEFORE the first `migrate` is ever
# run against any database — switching after real migration history exists
# is painful in Django. No migrate has been run in this project yet, so
# Task 2 is still a clean, safe point to make that switch.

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

CELERY_BROKER_URL = REDIS_URL
CELERY_RESULT_BACKEND = "django-db"
CELERY_CACHE_BACKEND = "django-cache"
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = "UTC"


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
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]

MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"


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
