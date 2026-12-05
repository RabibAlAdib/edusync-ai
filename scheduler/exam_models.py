"""
scheduler.exam_models — exam room requests and the bookings they create.

These two tables belong to the Exam & Classroom Conflict Resolver. They sit
on top of the imported university timetable (the `university_data` app), not
on the older synthetic `Room` table, so every room, section and student that
the finder uses is real dataset data.

Flow of one request:

    faculty submits  ->  checker finds a free slot + room  ->  status
    "submitted" (or "no_slot")  ->  scheduling agent reviews  ->  validator
    re-checks every hard rule  ->  "approved" and one ExamBooking per room.

An ExamBooking row exists only for an approved request. The unique
constraint on (room, exam_date, slot) means the database itself refuses a
double-booked room, even if two agents click "approve" at the same moment.
"""

from __future__ import annotations

import datetime as dt

from django.conf import settings
from django.db import models

from .timeslots import SLOT_TIMES, slot_label


class ExamRoomRequest(models.Model):
    class ExamType(models.TextChoices):
        CLASS_TEST = "class_test", "Class test / quiz"
        MIDTERM = "midterm", "Mid-term"
        FINAL = "final", "Final"
        MAKEUP = "makeup", "Make-up exam"

    class Status(models.TextChoices):
        SUBMITTED = "submitted", "Checked, waiting for agent"
        NO_SLOT = "no_slot", "No free slot found"
        APPROVED = "approved", "Approved and booked"
        RETURNED = "returned", "Returned to faculty"
        CANCELLED = "cancelled", "Cancelled"

    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="exam_room_requests"
    )
    offering = models.ForeignKey(
        "university_data.UniversityOffering",
        on_delete=models.PROTECT,
        related_name="exam_room_requests",
    )
    section_nos = models.JSONField(
        default=list, blank=True, help_text="Empty list means every section of the course."
    )
    exam_type = models.CharField(max_length=20, choices=ExamType.choices, default=ExamType.CLASS_TEST)
    window_start = models.DateField()
    window_end = models.DateField()
    student_count = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.SUBMITTED)

    # The option that is currently proposed (best checker result) or booked.
    exam_date = models.DateField(null=True, blank=True)
    slot = models.CharField(max_length=4, blank=True)
    phase = models.CharField(max_length=10, blank=True, help_text="regular (ST/MW) or reserved (AR S1/S2)")
    suggestion = models.JSONField(
        default=list, blank=True, help_text="Top options from the last checker run."
    )
    checker_note = models.TextField(blank=True)

    agent_note = models.TextField(blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_exam_room_requests",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"Exam request #{self.pk} for {self.offering_id} ({self.get_status_display()})"

    @property
    def course_id(self) -> str:
        return self.offering.course.course_id

    @property
    def course_name(self) -> str:
        return self.offering.course.course_name

    @property
    def sections_label(self) -> str:
        return ", ".join(str(n) for n in self.section_nos) if self.section_nos else "all sections"

    @property
    def slot_text(self) -> str:
        if not self.exam_date or not self.slot:
            return "—"
        return f"{self.exam_date:%a %d %b %Y}, {slot_label(self.slot)}"

    @property
    def start_time(self) -> dt.time | None:
        return SLOT_TIMES[self.slot][0] if self.slot in SLOT_TIMES else None

    @property
    def end_time(self) -> dt.time | None:
        return SLOT_TIMES[self.slot][1] if self.slot in SLOT_TIMES else None


class ExamBooking(models.Model):
    """One room held for one approved exam at one date and slot."""

    request = models.ForeignKey(ExamRoomRequest, on_delete=models.CASCADE, related_name="bookings")
    room = models.ForeignKey(
        "university_data.UniversityRoom", on_delete=models.PROTECT, related_name="exam_bookings"
    )
    exam_date = models.DateField()
    slot = models.CharField(max_length=4)
    seats = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["exam_date", "slot", "room_id"]
        constraints = [
            # H1: a room hosts one exam at a time. Enforced by the database.
            models.UniqueConstraint(fields=["room", "exam_date", "slot"], name="unique_exam_room_slot"),
        ]

    def __str__(self) -> str:
        return f"{self.room_id} {self.exam_date} {self.slot} ({self.seats} seats)"
