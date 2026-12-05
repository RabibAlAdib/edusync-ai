"""
notifications — Week 10. One `Notification` row per in-app event, fed by
three Django signals from earlier apps (`scheduler`, `evaluation`) and
never the reverse import — this app sits after both of them in
`LOCAL_APPS`' dependency order, so it is allowed to listen to them, but
neither of them is allowed to import this app directly (see
`notifications/receivers.py`, the listening half).
"""

from __future__ import annotations

from django.conf import settings
from django.db import models


class Notification(models.Model):
    class Category(models.TextChoices):
        SCHEDULE_PUBLISHED = "schedule_published", "Exam schedule published"
        CONSTRAINT_RETURNED = "constraint_returned", "Constraint returned for correction"
        EVALUATION_REVIEWED = "evaluation_reviewed", "Homework evaluation reviewed"
        STUDENT_MESSAGE = "student_message", "New student message"
        FACULTY_REPLY = "faculty_reply", "Faculty reply"
        EXAM_ROOM = "exam_room", "Exam room booking"

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications"
    )
    category = models.CharField(max_length=30, choices=Category.choices)
    message = models.CharField(max_length=255)
    link = models.CharField(
        max_length=255, blank=True, help_text="Relative URL to the thing this notification is about."
    )
    read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["recipient", "read"])]

    def __str__(self) -> str:
        return f"{self.get_category_display()} -> {self.recipient} ({'read' if self.read else 'unread'})"
