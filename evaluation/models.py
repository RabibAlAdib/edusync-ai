"""
evaluation — faculty-approved homework/assignment grading (Week 7;
Chatbot Spec §5's evaluation flow + Custom Instruction.md rule #5:
"Suggested homework scores are estimates. Faculty approve or override.").

One `Evaluation` per homework-eval chat `Message`: when
`chat.services.handle_homework_eval()` gets a real vision result back, it
fires `chat.signals.homework_evaluated` and this app's own
`evaluation/signals.py` creates this row PENDING, with whatever score it
could parse out of the AI's free-text feedback (which may be none — see
`evaluation/services.py`). A PENDING row is never shown to the student as
final; only a faculty member's own decision — approve the AI's score
as-is, or override it — produces a `final_score`, which is what the
student's Assignments screen actually shows.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models

from courses.models import Course


class Evaluation(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending faculty review"
        APPROVED = "approved", "Approved (AI score accepted as-is)"
        OVERRIDDEN = "overridden", "Overridden by faculty"

    message = models.OneToOneField(
        "chat.Message",
        on_delete=models.CASCADE,
        related_name="evaluation",
        limit_choices_to={"sender": "student"},
    )
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="evaluations")
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="evaluations",
        limit_choices_to={"role": "student"},
    )
    max_score = models.PositiveIntegerField(default=100)

    ai_suggested_score = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text=(
            "Parsed from the AI's free-text feedback when a clear 'Score: "
            "N/M' pattern is present; null when it isn't — an estimate "
            "either way, never the final grade."
        ),
    )
    ai_feedback = models.TextField(blank=True)

    final_score = models.PositiveIntegerField(null=True, blank=True)
    faculty_feedback = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reviewed_evaluations",
        limit_choices_to={"role": "faculty"},
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"Evaluation #{self.pk} ({self.student} / {self.course.code})"
