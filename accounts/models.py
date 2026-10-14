"""
accounts — custom User with a role field, Department, and the
cross-cutting AuditLog.

Per the Development Implementation Plan (Section 3, Week 2): this app is
created first and AUTH_USER_MODEL must point here before the very first
migrate is ever run. Per the SRS Appendix B data model (FR-001–FR-004).
"""

from django.contrib.auth.models import AbstractUser
from django.db import models


class Department(models.Model):
    """A university department (e.g. CSE). Courses and Users belong to one."""

    name = models.CharField(max_length=150, unique=True)
    code = models.CharField(max_length=20, unique=True, help_text="e.g. CSE")

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.code


class User(AbstractUser):
    """
    EduSync AI's custom User.

    Adds the role field every permission check in the system is built on
    (FR-002: Admin / Faculty / Student) and an optional Department link.
    Inherits username, email, password, is_staff, is_superuser, etc. from
    Django's AbstractUser — no reason to rebuild those.
    """

    class Role(models.TextChoices):
        ADMIN = "admin", "Admin"
        FACULTY = "faculty", "Faculty"
        STUDENT = "student", "Student"

    role = models.CharField(max_length=20, choices=Role.choices)
    department = models.ForeignKey(
        Department,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="users",
    )

    # Convenience predicates used throughout templates/views instead of
    # comparing raw strings to `self.role` everywhere.
    @property
    def is_admin_role(self) -> bool:
        return self.role == self.Role.ADMIN

    @property
    def is_faculty(self) -> bool:
        return self.role == self.Role.FACULTY

    @property
    def is_student(self) -> bool:
        return self.role == self.Role.STUDENT

    def get_role_redirect_url(self) -> str:
        """Where to send this user right after login (Week 2 scope)."""
        return {
            self.Role.ADMIN: "/admin-portal/",
            self.Role.FACULTY: "/faculty/",
            self.Role.STUDENT: "/student/",
        }.get(self.role, "/")

    def __str__(self) -> str:
        return self.get_username()


class AuditLog(models.Model):
    """
    Cross-cutting audit trail.

    Every identified-chat view and every schedule change is written here
    (FR-004, FR-045) — built now, alongside User, rather than bolted on
    later once chat/scheduler exist and need it.
    """

    actor = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_entries",
    )
    action = models.CharField(max_length=100)
    target_type = models.CharField(
        max_length=100,
        help_text="e.g. 'ChatMessage', 'PublishedSchedule'",
    )
    target_id = models.CharField(max_length=100, blank=True)
    detail = models.JSONField(blank=True, default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["target_type", "target_id"]),
            models.Index(fields=["actor", "created_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.action} on {self.target_type}:{self.target_id} by {self.actor}"
