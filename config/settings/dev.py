"""
Local development settings.

Used by manage.py by default and by the "app" service in docker-compose.yml.
"""

from .base import *  # noqa: F401,F403
from .base import os

DEBUG = True

# "testserver" is the hostname Django's test Client uses by default.
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "0.0.0.0", "testserver"]

# Convenience fallback so a fresh checkout runs with `manage.py runserver`
# even before .env is filled in. Never used when DEBUG=False (prod.py).
if not SECRET_KEY:
    SECRET_KEY = "django-insecure-dev-only-change-me"

CSRF_TRUSTED_ORIGINS = os.environ.get(
    "CSRF_TRUSTED_ORIGINS", "http://localhost:8000,http://127.0.0.1:8000"
).split(",")

# Verbose errors are fine locally; email backend just prints to console.
EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
