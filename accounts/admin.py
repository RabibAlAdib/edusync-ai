from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import AuditLog, Department, User


@admin.register(User)
class EduSyncUserAdmin(UserAdmin):
    """
    Extends Django's built-in UserAdmin with the role/department fields
    this project adds. Keeps every stock UserAdmin feature (password
    change form, permissions widgets, search) rather than rebuilding it.
    """

    fieldsets = UserAdmin.fieldsets + (
        ("EduSync role", {"fields": ("role", "department")}),
    )
    list_display = ("username", "email", "role", "department", "is_staff")
    list_filter = UserAdmin.list_filter + ("role", "department")


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ("code", "name")
    search_fields = ("code", "name")


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "actor", "action", "target_type", "target_id")
    list_filter = ("target_type", "action")
    search_fields = ("target_id", "detail")
    readonly_fields = ("actor", "action", "target_type", "target_id", "detail", "created_at")

    def has_add_permission(self, request):
        # Audit entries are written by the system, never created by hand.
        return False
