"""
portal — AppSecret (the Admin "Secrets" screen's storage).

See portal/secrets.py for the encrypt/decrypt logic and the allowlist
of which .env variable names this table is allowed to hold. Nothing
should read or write this table directly except that module's
get_secret()/set_secret() — views and management commands go through
those, never the model.
"""

from django.conf import settings
from django.db import models


class AppSecret(models.Model):
    name = models.CharField(max_length=100, unique=True)
    encrypted_value = models.TextField()
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name
