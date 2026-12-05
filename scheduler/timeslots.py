"""
scheduler.timeslots — the weekly class grid of the campus, in one place.

The university timetable is not date based. Every section meets on one
"day pattern" and one slot, every week:

    ST = Sunday + Tuesday
    MW = Monday + Wednesday
    AR = Thursday + Saturday   (A = Saturday, R = Thursday)

The slot table below comes from the "Schedule Timing" sheet of the
dataset (S1..S7). Friday has no regular class.

Two things are special, and both come from the interview with the CSE
department manager:

* On AR days, S1 and S2 (08:00-11:10) carry no regular class. They are
  kept empty on purpose for make-up classes and exams.
* S7 (18:30-20:30) is an evening slot for a few programs. We do not use
  it for exams.
"""

from __future__ import annotations

import datetime as dt

# slot -> (start, end), 24 hour clock
SLOT_TIMES: dict[str, tuple[dt.time, dt.time]] = {
    "S1": (dt.time(8, 0), dt.time(9, 30)),
    "S2": (dt.time(9, 40), dt.time(11, 10)),
    "S3": (dt.time(11, 20), dt.time(12, 50)),
    "S4": (dt.time(13, 0), dt.time(14, 30)),
    "S5": (dt.time(14, 40), dt.time(16, 10)),
    "S6": (dt.time(16, 20), dt.time(17, 50)),
    "S7": (dt.time(18, 30), dt.time(20, 30)),
}

SLOT_ORDER = list(SLOT_TIMES)

# Slots we are willing to put an exam in on a regular (ST / MW) day.
REGULAR_EXAM_SLOTS = ["S1", "S2", "S3", "S4", "S5", "S6"]

# Slots kept free on AR days for make-up classes and exams.
RESERVED_AR_SLOTS = ["S1", "S2"]

PATTERNS = ("ST", "MW", "AR")

# datetime.date.weekday(): Monday = 0 ... Sunday = 6
_WEEKDAY_TO_PATTERN = {6: "ST", 1: "ST", 0: "MW", 2: "MW", 3: "AR", 5: "AR"}

PATTERN_LABEL = {
    "ST": "Sunday & Tuesday",
    "MW": "Monday & Wednesday",
    "AR": "Thursday & Saturday",
}


def pattern_of(date: dt.date) -> str | None:
    """Day pattern a calendar date belongs to, or None for a Friday."""
    return _WEEKDAY_TO_PATTERN.get(date.weekday())


def slot_label(slot: str) -> str:
    start, end = SLOT_TIMES[slot]
    return f"{slot} ({start:%H:%M}-{end:%H:%M})"


def daterange(start: dt.date, end: dt.date):
    day = start
    while day <= end:
        yield day
        day += dt.timedelta(days=1)
