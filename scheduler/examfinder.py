"""
scheduler.examfinder — find a common free slot and a room for one exam.

This is the core of the Exam & Classroom Conflict Resolver. It follows the
rule the project owner described, step by step:

1. Take every student enrolled in the course (all sections, or only the
   sections the faculty asked for).
2. Look at each student's regular weekly class schedule.
3. On a regular day (ST or MW), look for a slot between S1 and S6 where
   NO enrolled student has a class. The faculty member who will run the
   exam must also be free in that slot.
4. Skip the slot if any enrolled student already has another exam at that
   date and slot (a student must never face two exams at the same time).
5. If a slot passes, look for a room that is free at that time and has
   enough seats for the enrolled student count. We pick the smallest room
   that still fits (best fit), so big rooms stay free for big courses.
   If no single room is big enough, we combine rooms.
6. If there is no common free slot on ST or MW at all, we fall back to
   the AR days, but only slots S1 and S2, because those two are reserved
   for make-up classes and exams.

The functions in this file do not touch the database. They work on plain
Python data (see `FinderInput`), so they are fast to test and easy to
reason about. `scheduler.exam_data` is the thin layer that loads that data
from the imported timetable.

The rules use the SRS numbering:
    H1 one event per room per slot      H5 room type
    H2 room capacity                    H6 blackout dates
    H3 no student double-booked         H7 consecutive slots (one slot here)
    H4 no teacher double-booked         H8 locked entries never move
In this module H1-H6 are all HARD: a slot or room that breaks one of them
is never returned.
"""

from __future__ import annotations

import datetime as dt
from collections import Counter
from dataclasses import dataclass, field

from .timeslots import (
    REGULAR_EXAM_SLOTS,
    RESERVED_AR_SLOTS,
    daterange,
    pattern_of,
)


@dataclass(frozen=True)
class RoomInfo:
    room_no: str
    building: str
    floor: int
    room_type: str
    capacity: int


@dataclass
class FinderInput:
    """Everything the finder needs, as plain data."""

    students: set[str]
    window_start: dt.date
    window_end: dt.date
    rooms: list[RoomInfo]
    # student id -> {(pattern, slot)} the student has a regular class in
    student_class_slots: dict[str, set[tuple[str, str]]] = field(default_factory=dict)
    # {(pattern, slot)} where the faculty who runs the exam teaches
    faculty_class_slots: set[tuple[str, str]] = field(default_factory=set)
    # (date, slot) -> student ids that already have another exam then
    student_exam_slots: dict[tuple[dt.date, str], set[str]] = field(default_factory=dict)
    # room_no -> {(pattern, slot)} the room is used for a regular class
    room_class_slots: dict[str, set[tuple[str, str]]] = field(default_factory=dict)
    # {(room_no, date, slot)} already booked for another exam
    room_exam_slots: set[tuple[str, dt.date, str]] = field(default_factory=set)
    blocked_dates: set[dt.date] = field(default_factory=set)
    needed_room_type: str = "Classroom"
    home_building: str | None = None
    max_rooms: int = 6
    max_options: int = 10


@dataclass
class ExamOption:
    exam_date: dt.date
    slot: str
    pattern: str
    phase: str  # "regular" (ST/MW) or "reserved" (AR S1/S2)
    rooms: list[tuple[RoomInfo, int]]  # (room, seats used)
    student_count: int

    @property
    def room_numbers(self) -> list[str]:
        return [room.room_no for room, _ in self.rooms]

    @property
    def total_capacity(self) -> int:
        return sum(room.capacity for room, _ in self.rooms)

    def as_dict(self) -> dict:
        return {
            "date": self.exam_date.isoformat(),
            "slot": self.slot,
            "pattern": self.pattern,
            "phase": self.phase,
            "student_count": self.student_count,
            "rooms": [
                {"room_no": r.room_no, "building": r.building, "capacity": r.capacity, "seats": seats}
                for r, seats in self.rooms
            ],
        }


@dataclass
class FinderResult:
    options: list[ExamOption]
    rejected: Counter
    candidates_checked: int
    # The slot that came closest (fewest blocked students). Useful to tell the
    # admin "S3 on Sunday would work if 4 students had no class".
    near_miss: dict | None = None

    @property
    def best(self) -> ExamOption | None:
        return self.options[0] if self.options else None

    def explain(self) -> str:
        if self.options:
            best = self.options[0]
            rooms = ", ".join(best.room_numbers)
            return (
                f"Found {len(self.options)} option(s). Best: {best.exam_date:%a %d %b %Y} "
                f"{best.slot} in {rooms}."
            )
        parts = []
        labels = {
            "student_class": "a student has a class",
            "student_exam": "a student has another exam",
            "faculty_class": "the faculty member is teaching",
            "no_room": "no free room is big enough",
            "blackout": "the date is a holiday",
            "no_day_pattern": "Friday has no class pattern",
        }
        for key, count in self.rejected.most_common():
            parts.append(f"{count} slot(s) rejected because {labels.get(key, key)}")
        text = "No free slot found. " + "; ".join(parts) + "." if parts else "No free slot found."
        if self.near_miss:
            nm = self.near_miss
            text += (
                f" Closest was {nm['date']} {nm['slot']}, blocked for {nm['blocked_students']} student(s)."
            )
        return text


# ----------------------------------------------------------------------
# Room allocation
# ----------------------------------------------------------------------


def allocate_rooms(
    needed: int,
    free_rooms: list[RoomInfo],
    *,
    home_building: str | None = None,
    max_rooms: int = 6,
) -> list[tuple[RoomInfo, int]] | None:
    """
    Pick room(s) for `needed` students from `free_rooms`.

    One room if any room is big enough: the smallest one that fits (best fit),
    preferring the course's home building. Otherwise combine rooms, biggest
    first, and swap the last one for the smallest room that still covers what
    is left. Returns None if the free rooms together cannot hold everyone.
    """
    if needed <= 0:
        return []

    def key(room: RoomInfo):
        return (room.capacity, 0 if room.building == home_building else 1, room.room_no)

    fits = [r for r in free_rooms if r.capacity >= needed]
    if fits:
        best = min(fits, key=key)
        return [(best, needed)]

    pool = sorted(free_rooms, key=lambda r: (-r.capacity, 0 if r.building == home_building else 1, r.room_no))
    chosen: list[RoomInfo] = []
    remaining = needed
    for room in pool:
        if remaining <= 0 or len(chosen) >= max_rooms:
            break
        chosen.append(room)
        remaining -= room.capacity
    if remaining > 0:
        return None

    # Try to shrink the last room: replace it with the smallest unused room
    # that still covers what the earlier rooms leave over.
    if len(chosen) > 1:
        covered_by_others = sum(r.capacity for r in chosen[:-1])
        need_last = needed - covered_by_others
        unused = [r for r in free_rooms if r not in chosen[:-1] and r.capacity >= need_last]
        if unused:
            chosen[-1] = min(unused, key=key)

    allocation: list[tuple[RoomInfo, int]] = []
    left = needed
    for room in chosen:
        seats = min(room.capacity, left)
        allocation.append((room, seats))
        left -= seats
    return allocation


# ----------------------------------------------------------------------
# The finder
# ----------------------------------------------------------------------


def _candidate_days(data: FinderInput, patterns: set[str]):
    for day in daterange(data.window_start, data.window_end):
        pat = pattern_of(day)
        if pat in patterns:
            yield day, pat


def _check_candidate(
    data: FinderInput,
    busy_students: dict[tuple[str, str], set[str]],
    day: dt.date,
    pat: str,
    slot: str,
    rejected: Counter,
    best_miss: list,
) -> list[tuple[RoomInfo, int]] | None:
    """Run every hard rule on one (date, slot). Return the room plan or None."""
    if day in data.blocked_dates:
        rejected["blackout"] += 1
        return None

    class_blocked = busy_students.get((pat, slot), set())
    exam_blocked = data.student_exam_slots.get((day, slot), set()) & data.students
    blocked_total = len(class_blocked) + len(exam_blocked - class_blocked)

    if blocked_total:
        rejected["student_class" if class_blocked else "student_exam"] += 1
        if best_miss[0] is None or blocked_total < best_miss[0]["blocked_students"]:
            best_miss[0] = {
                "date": day.isoformat(),
                "slot": slot,
                "pattern": pat,
                "blocked_students": blocked_total,
                "sample": sorted(class_blocked | exam_blocked)[:10],
            }
        return None

    if (pat, slot) in data.faculty_class_slots:
        rejected["faculty_class"] += 1
        return None

    free_rooms = [
        room
        for room in data.rooms
        if room.room_type == data.needed_room_type
        and (pat, slot) not in data.room_class_slots.get(room.room_no, ())
        and (room.room_no, day, slot) not in data.room_exam_slots
    ]
    plan = allocate_rooms(
        len(data.students), free_rooms, home_building=data.home_building, max_rooms=data.max_rooms
    )
    if plan is None:
        rejected["no_room"] += 1
        return None
    return plan


def find_exam_slots(data: FinderInput) -> FinderResult:
    """
    Search the window and return ranked options (earliest first).

    Phase 1 looks at regular days (ST, MW), slots S1..S6. Phase 2 (AR days,
    slots S1 and S2 only) runs only when phase 1 found nothing.
    """
    busy_students: dict[tuple[str, str], set[str]] = {}
    for student in data.students:
        for key in data.student_class_slots.get(student, ()):
            busy_students.setdefault(key, set()).add(student)

    rejected: Counter = Counter()
    best_miss: list = [None]
    checked = 0
    options: list[ExamOption] = []
    count = len(data.students)

    phases = [
        ("regular", {"ST", "MW"}, REGULAR_EXAM_SLOTS),
        ("reserved", {"AR"}, RESERVED_AR_SLOTS),
    ]
    for phase, patterns, slots in phases:
        for day, pat in _candidate_days(data, patterns):
            for slot in slots:
                checked += 1
                plan = _check_candidate(data, busy_students, day, pat, slot, rejected, best_miss)
                if plan is None:
                    continue
                options.append(
                    ExamOption(
                        exam_date=day,
                        slot=slot,
                        pattern=pat,
                        phase=phase,
                        rooms=plan,
                        student_count=count,
                    )
                )
                if len(options) >= data.max_options:
                    break
            if len(options) >= data.max_options:
                break
        if options:
            break  # the user's rule: use AR only when ST/MW has nothing

    return FinderResult(
        options=options,
        rejected=rejected,
        candidates_checked=checked,
        near_miss=None if options else best_miss[0],
    )
