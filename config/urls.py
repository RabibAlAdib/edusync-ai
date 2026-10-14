"""
URL configuration for config project.

Top level only routes to each app's own urls.py (portal owns the root "/"
and the three role-dashboard prefixes; accounts owns login/logout).
"""

from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/", include("accounts.urls")),
    path("", include("courses.urls")),
    path("", include("ingestion.urls")),
    path("", include("portal.urls")),
]
