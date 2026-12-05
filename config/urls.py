"""
URL configuration for config project.

Top level only routes to each app's own urls.py (portal owns the root "/"
and the three role-dashboard prefixes; accounts owns login/logout).
"""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/", include("accounts.urls")),
    path("", include("courses.urls")),
    path("", include("ingestion.urls")),
    path("student/chat/", include("chat.urls")),
    path("faculty/chat/", include("chat.faculty_urls")),
    path("", include("chat.direct_urls")),
    path("", include("evaluation.urls")),
    path("", include("scheduler.urls")),
    path("", include("notifications.urls")),
    path("", include("portal.urls")),
]

if settings.DEBUG:
    # Dev-only: serve MEDIA_ROOT (chat attachments, homework uploads) the
    # way a real deploy's web server/object storage would. Never active in
    # prod (DEBUG is always False there) — a real deploy needs its own
    # static/media serving (Nginx, S3/GCS, etc.), out of scope this week.
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
