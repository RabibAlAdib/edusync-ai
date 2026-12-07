"""
Production settings.

Used by the production WSGI entrypoint and single-service deployments.
"""

import json

from .base import *  # noqa: F401,F403
from .base import os

DEBUG = False

DEMO_LOGIN_PASSWORD = os.environ.get("DEMO_LOGIN_PASSWORD", "")
SHOW_DEMO_LOGIN_PASSWORDS = (
    os.environ.get("VERCEL_ENV") == "preview"
    and os.environ.get("SHOW_DEMO_LOGIN_PASSWORDS", "").lower() == "true"
    and bool(DEMO_LOGIN_PASSWORD)
)


def _host_list(value):
    value = value.strip()
    if value.startswith("["):
        try:
            hosts = json.loads(value)
        except json.JSONDecodeError as exc:
            raise RuntimeError("DJANGO_ALLOWED_HOSTS must be comma-separated hosts or a JSON list.") from exc
        if not isinstance(hosts, list) or not all(isinstance(host, str) for host in hosts):
            raise RuntimeError("DJANGO_ALLOWED_HOSTS JSON value must be a list of host strings.")
    else:
        hosts = value.split(",")
    return [
        host.strip().removeprefix("https://").removeprefix("http://").rstrip("/")
        for host in hosts
        if host.strip()
    ]


ALLOWED_HOSTS = _host_list(os.environ.get("DJANGO_ALLOWED_HOSTS", ""))
vercel_hosts = {
    os.environ.get(name, "").strip().removeprefix("https://").removeprefix("http://").rstrip("/")
    for name in ("VERCEL_URL", "VERCEL_BRANCH_URL", "VERCEL_PROJECT_PRODUCTION_URL")
}
vercel_hosts.discard("")
ALLOWED_HOSTS.extend(host for host in vercel_hosts if host not in ALLOWED_HOSTS)

if not SECRET_KEY:
    raise RuntimeError(
        "DJANGO_SECRET_KEY must be set in the environment when running with "
        "config.settings.prod."
    )

CSRF_TRUSTED_ORIGINS = [
    o.strip()
    for o in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",")
    if o.strip()
]
for vercel_host in vercel_hosts:
    vercel_origin = f"https://{vercel_host}"
    if vercel_origin not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(vercel_origin)

# Hardening (SRS Appendix — security NFRs). Relies on TLS being terminated
# in front of Django (Nginx / PaaS load balancer) in deployment.
SECURE_SSL_REDIRECT = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
X_FRAME_OPTIONS = "DENY"

EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
EMAIL_HOST = os.environ.get("EMAIL_HOST", "")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
EMAIL_USE_TLS = True
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
