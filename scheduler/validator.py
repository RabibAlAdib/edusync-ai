"""
scheduler.validator — an independent check of every hard rule (FR-065).

The finder in `examfinder.py` decides where an exam *could* go. This module
does not trust it. It takes a proposed placement (date, slot, rooms) and
re-checks every hard rule straight from the database with its own queries.
A booking is only saved when this validator returns no violations, so a bug
in the finder can never put a bad exam on the published schedule.

Hard rules (SRS numbering):
    H1  a room holds one event at a time (other exam, or a regular class)
    H2  the rooms together hold every student, and no room is over capacity
    H3  no student has a class, or a second exam, at the same time
    H4  the teacher is not teaching another class at the same time
    H5  the room type matches the course (classroom for theory, lab for lab)
    H6  the date is not a holiday and falls on a class day
    H7  one slot per exam, so consecutive slots never apply (always passes)
    H8  approved bookings are locked: only the original request can own them
"""

from __future__ import annotations

import datetime as dt
from collections import Counter
from dataclasses import dataclass, field

from university_data.models import (
    UniversityAcademicCalendarEvent,
    UniversityRoom,
    UniversityScheduleTiming,
    UniversitySection,
    UniversityStudentEnrollment,
)

from .exam_models import ExamBooking, ExamRoomRequest
from .timeslots import REGULAR_EXAM_SLOTS, RESERVED_AR_SLOTS, pattern_of


@dataclass
class Violation:
    rule: str
    message: str
    detail: dict = field(default_factory=dict)

    def __str__(self) -> str:
        return f"{self.rule}: {self.message}"


def _student_ids(offering_id: str, section_nos: list[int]) -> set[str]:
    qs = UniversityStudentEnrollment.objects.filter(offered_course_id=offering_id)
    if section_nos:
        qs = qs.filter(section_no__in=section_nos)
    return set(qs.values_list("student_id", flat=True))


def validate_placement(
    offering_id: str,
    section_nos: list[int],
    exam_date: dt.date,
    slot: str,
    rooms: list[tuple[str, int]],
    *,
    exclude_request_id: int | None = None,
) -> list[Violation]:
    """Check one proposed exam. `rooms` is [(room_no, seats_used), ...]."""
    problems: list[Violation] = []
    pattern = pattern_of(exam_date)

    # --- H6: date and slot policy -----------------------------------
    if pattern is None:
        problems.append(Violation("H6", f"{exam_date:%A} has no regular class pattern."))
    else:
        allowed = REGULAR_EXAM_SLOTS if pattern in ("ST", "MW") else RESERVED_AR_SLOTS
        if slot not in allowed:
            problems.append(
                Violation(
                    "H6",
                    f"Slot {slot} is not an exam slot on {pattern} days (allowed: {', '.join(allowed)}).",
                )
            )
    holiday = UniversityAcademicCalendarEvent.objects.filter(
        event__icontains="holiday", start_date__lte=exam_date, end_date__gte=exam_date
    ).first()
    if holiday:
        problems.append(Violation("H6", f"{exam_date} is inside '{holiday.event}'."))

    sections = UniversitySection.objects.filter(offered_course_id=offering_id)
    if section_nos:
        sections = sections.filter(section_no__in=section_nos)
    sections = list(sections.select_related("room"))
    students = _student_ids(offering_id, section_nos)

    if pattern is not None:
        # --- H3: students --------------------------------------------
        with_class = (
            UniversityStudentEnrollment.objects.filter(student_id__in=students, day=pattern, slot=slot)
            .values_list("student_id", flat=True)
            .distinct()
        )
        with_class = list(with_class)
        if with_class:
            problems.append(
                Violation(
                    "H3",
                    f"{len(with_class)} student(s) have a regular class at {pattern} {slot}.",
                    {"students": with_class[:10]},
                )
            )
        other_exams = ExamRoomRequest.objects.filter(
            status=ExamRoomRequest.Status.APPROVED, exam_date=exam_date, slot=slot
        )
        if exclude_request_id:
            other_exams = other_exams.exclude(pk=exclude_request_id)
        clash: set[str] = set()
        for other in other_exams:
            clash |= students & _student_ids(other.offering_id, other.section_nos)
        if clash:
            problems.append(
                Violation(
                    "H3",
                    f"{len(clash)} student(s) already have another exam at {exam_date} {slot}.",
                    {"students": sorted(clash)[:10]},
                )
            )

        # --- H4: teacher ---------------------------------------------
        faculty_ids = {s.faculty_id for s in sections}
        teaching = list(
            UniversityScheduleTiming.objects.filter(faculty_id__in=faculty_ids, day=pattern, slot=slot)
            .values_list("faculty_id", flat=True)
            .distinct()
        )
        if teaching:
            problems.append(
                Violation("H4", f"Faculty {', '.join(teaching)} teach(es) a class at {pattern} {slot}.")
            )

    # --- H1, H2, H5: rooms --------------------------------------------
    if not rooms:
        problems.append(Violation("H2", "No room was given."))
    room_rows = {r.room_no: r for r in UniversityRoom.objects.filter(room_no__in=[n for n, _ in rooms])}
    needed_type = (
        Counter(s.room.room_type for s in sections).most_common(1)[0][0] if sections else "Classroom"
    )
    seat_total = 0
    capacity_total = 0
    for room_no, seats in rooms:
        room = room_rows.get(room_no)
        if room is None:
            problems.append(Violation("H1", f"Room {room_no} does not exist."))
            continue
        seat_total += seats
        capacity_total += room.capacity
        if seats > room.capacity:
            problems.append(
                Violation("H2", f"{room_no} holds {room.capacity} but {seats} seats were planned.")
            )
        if room.room_type != needed_type:
            problems.append(
                Violation("H5", f"{room_no} is a {room.room_type}; this course needs a {needed_type}.")
            )
        if (
            pattern is not None
            and UniversityScheduleTiming.objects.filter(room_id=room_no, day=pattern, slot=slot).exists()
        ):
            problems.append(Violation("H1", f"{room_no} has a regular class at {pattern} {slot}."))
        taken = ExamBooking.objects.filter(room_id=room_no, exam_date=exam_date, slot=slot)
        if exclude_request_id:
            taken = taken.exclude(request_id=exclude_request_id)
        if taken.exists():
            problems.append(Violation("H1", f"{room_no} is already booked for another exam then."))
    if rooms and seat_total < len(students):
        problems.append(
            Violation("H2", f"Rooms seat {seat_total} but {len(students)} students are enrolled.")
        )
    if rooms and capacity_total < len(students):
        problems.append(
            Violation("H2", f"Total capacity {capacity_total} is below {len(students)} students.")
        )

    # --- H7: one slot per exam, nothing to check -----------------------
    return problems


def validate_request(req: ExamRoomRequest) -> list[Violation]:
    """Re-check a request that already has a slot and (if approved) bookings."""
    if not req.exam_date or not req.slot:
        return [Violation("H6", "The request has no date or slot yet.")]
    if req.status == ExamRoomRequest.Status.APPROVED:
        rooms = [(b.room_id, b.seats) for b in req.bookings.all()]
        problems = validate_placement(
            req.offering_id, req.section_nos, req.exam_date, req.slot, rooms, exclude_request_id=req.pk
        )
        # H8: a locked booking must match its own request.
        for booking in req.bookings.all():
            if booking.exam_date != req.exam_date or booking.slot != req.slot:
                problems.append(
                    Violation("H8", f"Booking in {booking.room_id} differs from the approved date/slot.")
                )
        return problems
    best = (req.suggestion or [None])[0]
    if not best:
        return [Violation("H2", "No room plan is attached to this request.")]
    rooms = [(r["room_no"], r["seats"]) for r in best["rooms"]]
    return validate_placement(
        req.offering_id, req.section_nos, req.exam_date, req.slot, rooms, exclude_request_id=req.pk
    )


def validate_all_bookings() -> dict[int, list[Violation]]:
    """Run the validator over every approved request. Empty dict means all clean."""
    report: dict[int, list[Violation]] = {}
    approved = ExamRoomRequest.objects.filter(status=ExamRoomRequest.Status.APPROVED).prefetch_related(
        "bookings"
    )
    for req in approved:
        problems = validate_request(req)
        if problems:
            report[req.pk] = problems
    # H8 the other way round: a booking whose request is not approved.
    orphans = ExamBooking.objects.exclude(request__status=ExamRoomRequest.Status.APPROVED)
    for booking in orphans:
        report.setdefault(booking.request_id, []).append(
            Violation("H8", f"Booking {booking} belongs to a request that is not approved.")
        )
    return report
