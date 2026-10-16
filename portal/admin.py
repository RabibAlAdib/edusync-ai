from django.contrib import admin

from .models import AppSecret


@admin.register(AppSecret)
class AppSecretAdmin(admin.ModelAdmin):
    # encrypted_value deliberately excluded — this screen shows which
    # secrets are set, never their value, even encrypted.
    list_display = ("name", "updated_at", "updated_by")
    readonly_fields = ("name", "encrypted_value", "updated_at", "updated_by")

    def has_add_permission(self, request):
        # Secrets are added through the Admin "Secrets" upload screen
        # (which encrypts them), never typed into django.contrib.admin.
        return False
