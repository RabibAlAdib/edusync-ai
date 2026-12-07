"""
Local development settings.

Used by manage.py by default.
"""

from .base import *  # noqa: F401,F403
from .base import os

DEBUG = True
DEMO_LOGIN_PASSWORD = os.environ.get("DEMO_LOGIN_PASSWORD", "")
SHOW_DEMO_LOGIN_PASSWORDS = bool(DEMO_LOGIN_PASSWORD)

# "testserver" is the hostname Django's test Client uses by default.
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "0.0.0.0", "testserver"]

# Convenience fallback so a fresh checkout runs with `manage.py runserver`
# even before .env is filled in. Never used when DEBUG=False (prod.py).
if not SECRET_KEY:
    SECRET_KEY = "django-insecure-dev-only-change-me"

CSRF_TRUSTED_ORIGINS = os.environ.get(
    "CSRF_TRUSTED_ORIGINS", "http://localhost:8000,http://127.0.0.1:8000"
).split(",")

# A local checkout should not require Redis for development or tests.
# Production keeps the shared Redis cache configured in base.py.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "edusync-dev",
    }
}

# Verbose errors are fine locally; email backend just prints to console.
EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
