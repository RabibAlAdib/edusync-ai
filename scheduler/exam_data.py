"""
scheduler.exam_data — loads real timetable data for the exam finder.

Everything the finder needs comes from database lookups on the imported
university dataset (design rule 1: dates, times and rooms are never invented):

    UniversityStudentEnrollment  who is in which section, and when it meets
    UniversityScheduleTiming     which room and teacher each section uses
    UniversityRoom               the real rooms, with capacity and type
    ExamBooking                  rooms already held for other exams

`load_finder_input` returns a plain `FinderInput` plus a small `meta` dict
that the pages can show (sections, faculty, student count).
"""

from __future__ import annotations

import datetime as dt
from collections import Counter

from django.db.models import Q

from university_data.models import (
    UniversityAcademicCalendarEvent,
    UniversityOffering,
    UniversityRoom,
    UniversityScheduleTiming,
    UniversitySection,
    UniversityStudentEnrollment,
)

from .exam_models import ExamBooking, ExamRoomRequest
from .examfinder import FinderInput, RoomInfo
from .timeslots import daterange


def student_ids_for(offering_id: str, section_nos: list[int] | None = None) -> set[str]:
    qs = UniversityStudentEnrollment.objects.filter(offered_course_id=offering_id)
    if section_nos:
        qs = qs.filter(section_no__in=section_nos)
    return set(qs.values_list("student_id", flat=True))


def blocked_dates_between(start: dt.date, end: dt.date) -> set[dt.date]:
    """Dates inside a calendar event whose name says 'holiday' (H6)."""
    events = UniversityAcademicCalendarEvent.objects.filter(
        event__icontains="holiday", start_date__lte=end, end_date__gte=start
    )
    days: set[dt.date] = set()
    for event in events:
        for day in daterange(max(event.start_date, start), min(event.end_date, end)):
            days.add(day)
    return days


def room_infos() -> list[RoomInfo]:
    return [
        RoomInfo(
            room_no=r.room_no,
            building=r.building_no,
            floor=r.floor_no,
            room_type=r.room_type,
            capacity=r.capacity,
        )
        for r in UniversityRoom.objects.all()
    ]


def weekly_room_usage() -> dict[str, set[tuple[str, str]]]:
    usage: dict[str, set[tuple[str, str]]] = {}
    for room_id, pattern, slot in UniversityScheduleTiming.objects.values_list("room_id", "day", "slot"):
        usage.setdefault(room_id, set()).add((pattern, slot))
    return usage


def exam_student_slots(
    start: dt.date, end: dt.date, exclude_request_id: int | None = None
) -> dict[tuple[dt.date, str], set[str]]:
    """(date, slot) -> students who already sit another approved exam then."""
    result: dict[tuple[dt.date, str], set[str]] = {}
    approved = ExamRoomRequest.objects.filter(
        status=ExamRoomRequest.Status.APPROVED, exam_date__range=(start, end)
    )
    if exclude_request_id:
        approved = approved.exclude(pk=exclude_request_id)
    for req in approved:
        ids = student_ids_for(req.offering_id, req.section_nos)
        result.setdefault((req.exam_date, req.slot), set()).update(ids)
    return result


def booked_room_slots(
    start: dt.date, end: dt.date, exclude_request_id: int | None = None
) -> set[tuple[str, dt.date, str]]:
    qs = ExamBooking.objects.filter(exam_date__range=(start, end))
    if exclude_request_id:
        qs = qs.exclude(request_id=exclude_request_id)
    return set(qs.values_list("room_id", "exam_date", "slot"))


def load_finder_input(
    offering: UniversityOffering,
    section_nos: list[int] | None,
    window_start: dt.date,
    window_end: dt.date,
    *,
    exclude_request_id: int | None = None,
    max_options: int = 10,
) -> tuple[FinderInput, dict]:
    sections = list(
        UniversitySection.objects.filter(offered_course=offering)
        .select_related("room", "faculty")
        .order_by("section_no")
    )
    if section_nos:
        sections = [s for s in sections if s.section_no in set(section_nos)]

    students = student_ids_for(offering.offered_course_id, section_nos)

    student_slots: dict[str, set[tuple[str, str]]] = {}
    rows = UniversityStudentEnrollment.objects.filter(student_id__in=students).values_list(
        "student_id", "day", "slot"
    )
    for student_id, pattern, slot in rows:
        student_slots.setdefault(student_id, set()).add((pattern, slot))

    faculty_ids = {s.faculty_id for s in sections}
    faculty_slots = set(
        UniversityScheduleTiming.objects.filter(faculty_id__in=faculty_ids).values_list("day", "slot")
    )

    # Same kind of room as the course normally uses; the building the course
    # normally sits in is preferred when two rooms fit equally well.
    type_counts = Counter(s.room.room_type for s in sections)
    needed_type = type_counts.most_common(1)[0][0] if type_counts else "Classroom"
    building_counts = Counter(s.room.building_no for s in sections)
    home_building = building_counts.most_common(1)[0][0] if building_counts else None

    data = FinderInput(
        students=students,
        window_start=window_start,
        window_end=window_end,
        rooms=room_infos(),
        student_class_slots=student_slots,
        faculty_class_slots=faculty_slots,
        student_exam_slots=exam_student_slots(window_start, window_end, exclude_request_id),
        room_class_slots=weekly_room_usage(),
        room_exam_slots=booked_room_slots(window_start, window_end, exclude_request_id),
        blocked_dates=blocked_dates_between(window_start, window_end),
        needed_room_type=needed_type,
        home_building=home_building,
        max_options=max_options,
    )
    meta = {
        "sections": [s.section_no for s in sections],
        "faculty": sorted(faculty_ids),
        "student_count": len(students),
        "room_type": needed_type,
        "home_building": home_building,
    }
    return data, meta


def offerings_for_faculty(faculty) -> "models.QuerySet":  # noqa: F821
    """Offerings for assigned catalog courses or sections taught by this faculty."""
    return (
        UniversityOffering.objects.filter(
            Q(sections__faculty=faculty) | Q(course__assigned_faculty=faculty)
        )
        .distinct()
        .select_related("course")
        .order_by("offered_course_id")
    )
