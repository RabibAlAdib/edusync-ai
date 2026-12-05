"""
chat — Conversation + Message (Week 5: skeleton).

One Conversation per student per course (course-scoped, since RAG answers
are only ever drawn from that course's faculty-approved material — FR-006).
Each exchange is two Message rows: a "student" row (classified into one of
the 4 intents by chat.intents.classify_intent at send time) and a paired
"assistant" row created empty (`is_complete=False`) the moment the student
message is saved, then filled in by the SSE stream view as the reply is
produced. A page reload mid-stream therefore shows a real "thinking…" row
instead of nothing, and `is_complete` is what the stream view uses to tell
a fresh request from a reconnect.

`SolutionFormat` (Week 6) is a separate, simpler model: faculty-uploaded
solved-example images, looked up directly rather than retrieved by RAG —
see its own docstring below.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models

from accounts.validators import homework_attachment_validators, image_upload_validators
from courses.models import Course

from .intents import Intent


class Conversation(models.Model):
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="conversations",
        limit_choices_to={"role": "student"},
    )
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="conversations")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self) -> str:
        return f"{self.student} / {self.course.code} (#{self.pk})"


class FacultyMessageThread(models.Model):
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="faculty_message_threads",
        limit_choices_to={"role": "student"},
    )
    faculty = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="student_message_threads",
        limit_choices_to={"role": "faculty"},
    )
    subject = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self) -> str:
        return f"{self.subject} — {self.student} to {self.faculty}"


class FacultyMessageEntry(models.Model):
    thread = models.ForeignKey(
        FacultyMessageThread, on_delete=models.CASCADE, related_name="messages"
    )
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    content = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self) -> str:
        return f"{self.sender}: {self.content[:40]!r}"


class Message(models.Model):
    class Sender(models.TextChoices):
        STUDENT = "student", "Student"
        ASSISTANT = "assistant", "Assistant"

    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name="messages")
    sender = models.CharField(max_length=10, choices=Sender.choices)
    content = models.TextField(blank=True)

    # Set on "student" rows by chat.intents.classify_intent; blank on
    # "assistant" rows (an assistant reply doesn't have its own intent, it
    # answers the student row's intent — see `replies_to`).
    intent = models.CharField(max_length=20, choices=Intent.CHOICES, blank=True)

    # Populated once real RAG retrieval exists (Week 6): a list of
    # {"source_file": "...", "chunk_id": N} dicts the answer cites.
    citations = models.JSONField(default=list, blank=True)

    needs_faculty_attention = models.BooleanField(
        default=False,
        help_text="True on an escalation, or when a path's real backend isn't configured yet.",
    )

    # Homework/exam-paper image or PDF for the vision-evaluation path
    # (Chatbot Spec §5). Attached to the *student* row; the assistant's
    # reply explains what happened with it.
    attachment = models.FileField(
        upload_to="chat_attachments/%Y/%m/",
        null=True,
        blank=True,
        validators=homework_attachment_validators,
    )

    # Only meaningful on "assistant" rows — see the class docstring.
    is_complete = models.BooleanField(default=True)

    # Only set on "assistant" rows: the student row this one answers.
    replies_to = models.OneToOneField(
        "self",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="assistant_reply",
        limit_choices_to={"sender": Sender.STUDENT},
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self) -> str:
        return f"{self.sender}: {self.content[:40]!r}"

    @property
    def attachment_filename(self) -> str:
        if not self.attachment:
            return ""
        return self.attachment.name.rsplit("/", 1)[-1]


class SolutionFormat(models.Model):
    """
    Faculty-shared solved-example material (Chatbot Spec §2's
    "solution-format / top-paper training"; Week 6).

    Delivered to students verbatim when they ask about answer format —
    a database lookup (chat.services._handle_solution_format), never a
    generated answer, the same "structured fact, not model guess"
    principle Custom Instruction.md rule #1 applies to exam dates.
    """

    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="solution_formats")
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="uploaded_solution_formats",
        limit_choices_to={"role": "faculty"},
    )
    title = models.CharField(max_length=200)
    note = models.TextField(
        blank=True, help_text="Faculty's explanation of the format shown in the image."
    )
    image = models.ImageField(
        upload_to="solution_formats/%Y/%m/", validators=image_upload_validators
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.title} ({self.course.code})"
