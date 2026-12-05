"""
scheduler.conflict_checker — what the admin sees about the timetable.

Two jobs:

1. `timetable_conflicts()` scans the imported weekly timetable and lists
   every clash: a room, a teacher or a student placed twice in one slot,
   and sections that are bigger than their room. On the current demo
   dataset all of these lists should be empty, which is itself a useful
   health check after each import.

2. `free_rooms_at()` / `free_room_matrix()` answer the admin's other
   question: "which rooms are free, at what slot?" so a make-up class or an
   extra exam can be placed by hand.

All numbers come from database queries (design rule 1).
"""

from __future__ import annotations

import datetime as dt

from django.db.models import Count, F

from university_data.models import (
    UniversityRoom,
    UniversityScheduleTiming,
    UniversitySection,
    UniversityStudentEnrollment,
)

from .exam_models import ExamBooking
from .timeslots import PATTERN_LABEL, PATTERNS, SLOT_ORDER, pattern_of


def _clashes(queryset, fields: list[str]) -> list[dict]:
    rows = queryset.values(*fields).annotate(n=Count("id")).filter(n__gt=1).order_by(*fields)
    return list(rows)


def timetable_conflicts(limit: int = 25) -> dict[str, dict]:
    room = _clashes(UniversityScheduleTiming.objects.all(), ["room_id", "day", "slot"])
    faculty = _clashes(UniversityScheduleTiming.objects.all(), ["faculty_id", "day", "slot"])
    student = _clashes(UniversityStudentEnrollment.objects.all(), ["student_id", "day", "slot"])
    capacity = list(
        UniversitySection.objects.filter(student_count__gt=F("room__capacity")).values(
            "offered_course_id", "section_no", "student_count", "room_id", "room__capacity"
        )
    )
    return {
        "room": {
            "title": "Room used twice in one slot (H1)",
            "count": len(room),
            "rows": room[:limit],
        },
        "faculty": {
            "title": "Teacher in two classes at once (H4)",
            "count": len(faculty),
            "rows": faculty[:limit],
        },
        "student": {
            "title": "Student in two classes at once (H3)",
            "count": len(student),
            "rows": student[:limit],
        },
        "capacity": {
            "title": "Section bigger than its room (H2)",
            "count": len(capacity),
            "rows": capacity[:limit],
        },
    }


def free_rooms_at(
    exam_date: dt.date,
    slot: str,
    *,
    min_capacity: int = 0,
    building: str = "",
    room_type: str = "",
) -> list[UniversityRoom]:
    """Rooms with no regular class and no exam at this date and slot."""
    pattern = pattern_of(exam_date)
    rooms = UniversityRoom.objects.all()
    if min_capacity:
        rooms = rooms.filter(capacity__gte=min_capacity)
    if building:
        rooms = rooms.filter(building_no=building)
    if room_type:
        rooms = rooms.filter(room_type=room_type)
    busy_class: set[str] = set()
    if pattern:
        busy_class = set(
            UniversityScheduleTiming.objects.filter(day=pattern, slot=slot).values_list("room_id", flat=True)
        )
    busy_exam = set(
        ExamBooking.objects.filter(exam_date=exam_date, slot=slot).values_list("room_id", flat=True)
    )
    return [r for r in rooms if r.room_no not in busy_class and r.room_no not in busy_exam]


def free_room_matrix(room_type: str = "Classroom") -> dict:
    """
    For each day pattern and slot: how many rooms of this type have no
    regular class. Gives the admin a one-glance picture of the week.
    """
    total = UniversityRoom.objects.filter(room_type=room_type).count()
    used = (
        UniversityScheduleTiming.objects.filter(room__room_type=room_type)
        .values("day", "slot")
        .annotate(n=Count("room_id", distinct=True))
    )
    busy = {(row["day"], row["slot"]): row["n"] for row in used}
    rows = []
    for pattern in PATTERNS:
        cells = []
        for slot in SLOT_ORDER:
            busy_count = busy.get((pattern, slot), 0)
            cells.append({"slot": slot, "free": total - busy_count, "busy": busy_count})
        rows.append({"pattern": pattern, "label": PATTERN_LABEL[pattern], "cells": cells})
    return {"total_rooms": total, "slots": SLOT_ORDER, "rows": rows}
