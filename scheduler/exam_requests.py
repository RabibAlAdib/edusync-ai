"""
scheduler.exam_requests — the workflow around one exam room request.

    submit_request()   faculty asks; the checker runs right away
    recheck_request()  run the checker again (data may have changed)
    approve_request()  the scheduling agent books it; the validator has the last word
    return_request()   the agent sends it back with a note
    cancel_request()   faculty withdraws it (bookings are released)

The finder only *suggests*. Nothing is booked until approve_request() has
re-run the finder on fresh data, picked an option, and the independent
validator found no hard-rule violation.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from django.db import IntegrityError, transaction
from django.utils import timezone

from university_data.models import UniversityOffering

from .exam_data import load_finder_input
from .exam_models import ExamBooking, ExamRoomRequest
from .examfinder import FinderResult, find_exam_slots
from .signals import exam_request_decided
from .validator import Violation, validate_placement


@dataclass
class ApproveOutcome:
    ok: bool
    message: str
    violations: list[Violation]


def run_checker(
    offering: UniversityOffering,
    section_nos: list[int] | None,
    window_start: dt.date,
    window_end: dt.date,
    *,
    exclude_request_id: int | None = None,
) -> tuple[FinderResult, dict]:
    data, meta = load_finder_input(
        offering, section_nos, window_start, window_end, exclude_request_id=exclude_request_id
    )
    return find_exam_slots(data), meta


def _store_result(req: ExamRoomRequest, result: FinderResult, meta: dict) -> None:
    req.student_count = meta["student_count"]
    req.suggestion = [option.as_dict() for option in result.options[:5]]
    req.checker_note = result.explain()
    best = result.best
    if best:
        req.exam_date, req.slot, req.phase = best.exam_date, best.slot, best.phase
        req.status = ExamRoomRequest.Status.SUBMITTED
    else:
        req.exam_date, req.slot, req.phase = None, "", ""
        req.status = ExamRoomRequest.Status.NO_SLOT


@transaction.atomic
def submit_request(
    user,
    offering: UniversityOffering,
    section_nos: list[int],
    exam_type: str,
    window_start: dt.date,
    window_end: dt.date,
) -> ExamRoomRequest:
    req = ExamRoomRequest(
        requested_by=user,
        offering=offering,
        section_nos=sorted(section_nos),
        exam_type=exam_type,
        window_start=window_start,
        window_end=window_end,
    )
    result, meta = run_checker(offering, req.section_nos, window_start, window_end)
    _store_result(req, result, meta)
    req.save()
    return req


def recheck_request(req: ExamRoomRequest) -> ExamRoomRequest:
    if req.status == ExamRoomRequest.Status.APPROVED:
        return req
    result, meta = run_checker(
        req.offering, req.section_nos, req.window_start, req.window_end, exclude_request_id=req.pk
    )
    _store_result(req, result, meta)
    req.save()
    return req


def approve_request(req_id: int, agent, option_index: int = 0) -> ApproveOutcome:
    """Book the chosen option, but only if the validator agrees."""
    try:
        with transaction.atomic():
            req = ExamRoomRequest.objects.select_for_update().get(pk=req_id)
            if req.status == ExamRoomRequest.Status.APPROVED:
                return ApproveOutcome(False, "This request is already approved.", [])
            if req.status == ExamRoomRequest.Status.CANCELLED:
                return ApproveOutcome(False, "This request was cancelled.", [])

            # Fresh run: another exam may have taken the slot since the faculty asked.
            result, meta = run_checker(
                req.offering, req.section_nos, req.window_start, req.window_end, exclude_request_id=req.pk
            )
            if not result.options:
                _store_result(req, result, meta)
                req.save()
                return ApproveOutcome(False, result.explain(), [])
            option = result.options[min(option_index, len(result.options) - 1)]
            rooms = [(room.room_no, seats) for room, seats in option.rooms]

            problems = validate_placement(
                req.offering_id,
                req.section_nos,
                option.exam_date,
                option.slot,
                rooms,
                exclude_request_id=req.pk,
            )
            if problems:
                return ApproveOutcome(False, "The validator rejected this placement.", problems)

            ExamBooking.objects.filter(request=req).delete()
            ExamBooking.objects.bulk_create(
                [
                    ExamBooking(
                        request=req,
                        room_id=room_no,
                        exam_date=option.exam_date,
                        slot=option.slot,
                        seats=seats,
                    )
                    for room_no, seats in rooms
                ]
            )
            req.student_count = meta["student_count"]
            req.exam_date, req.slot, req.phase = option.exam_date, option.slot, option.phase
            req.suggestion = [o.as_dict() for o in result.options[:5]]
            req.checker_note = result.explain()
            req.status = ExamRoomRequest.Status.APPROVED
            req.reviewed_by = agent
            req.reviewed_at = timezone.now()
            req.save()
            transaction.on_commit(
                lambda: exam_request_decided.send(sender=None, exam_request=req, approved=True)
            )
    except IntegrityError:
        # The unique (room, date, slot) constraint caught a race.
        return ApproveOutcome(False, "A room was just booked by someone else. Please check again.", [])
    return ApproveOutcome(True, f"Booked {req.slot_text}.", [])


@transaction.atomic
def return_request(req: ExamRoomRequest, agent, note: str) -> None:
    req.status = ExamRoomRequest.Status.RETURNED
    req.agent_note = note
    req.reviewed_by = agent
    req.reviewed_at = timezone.now()
    req.save()
    transaction.on_commit(lambda: exam_request_decided.send(sender=None, exam_request=req, approved=False))


@transaction.atomic
def cancel_request(req: ExamRoomRequest) -> None:
    req.bookings.all().delete()
    req.status = ExamRoomRequest.Status.CANCELLED
    req.save()


def preview_for_constraint(constraint) -> dict:
    """
    One-line checker verdict for an ExamConstraint waiting in the agent queue.

    This is what connects the scheduling agent's pre-check to the conflict
    checker: before the agent approves a submission, the page shows whether
    a common free slot and room really exist for that course.
    """
    if not constraint.catalog_course_id:
        return {
            "available": False,
            "text": "No imported timetable for this course, so it cannot be pre-checked.",
        }
    offering = (
        UniversityOffering.objects.filter(course_id=constraint.catalog_course_id)
        .order_by("-year", "-semester_no")
        .first()
    )
    if offering is None:
        return {"available": False, "text": "This course is not offered in the imported timetable."}
    dates = sorted(d for d in (_parse_date(x) for x in constraint.preferred_dates) if d)
    today = timezone.localdate()
    start = dates[0] if dates else today + dt.timedelta(days=1)
    end = dates[-1] if dates else start + dt.timedelta(days=14)
    if end < start:
        end = start
    result, meta = run_checker(offering, None, start, end)
    best = result.best
    return {
        "available": True,
        "ok": best is not None,
        "students": meta["student_count"],
        "window": f"{start} to {end}",
        "text": (
            f"Free slot: {best.exam_date:%a %d %b} {best.slot} in {', '.join(best.room_numbers)}."
            if best
            else result.explain()
        ),
    }


def _parse_date(value):
    try:
        return dt.date.fromisoformat(str(value))
    except ValueError:
        return None


def exam_rows_for(user) -> list[dict]:
    """
    Approved exam bookings that matter to this person: an admin sees all,
    a faculty member sees the ones they asked for, a student sees the ones
    for the sections they are enrolled in.
    """
    from university_data.models import UniversityStudent, UniversityStudentEnrollment

    approved = ExamRoomRequest.objects.filter(status=ExamRoomRequest.Status.APPROVED).select_related(
        "offering__course"
    )
    if user.role == "faculty":
        approved = approved.filter(requested_by=user)
    elif user.role == "student":
        student = UniversityStudent.objects.filter(user=user).first()
        if student is None:
            return []
        mine = set(
            UniversityStudentEnrollment.objects.filter(student=student).values_list(
                "offered_course_id", "section_no"
            )
        )
        approved = [
            r
            for r in approved.filter(offering_id__in={o for o, _ in mine})
            if not r.section_nos or any((r.offering_id, n) in mine for n in r.section_nos)
        ]
    rows = []
    for req in approved:
        rooms = ", ".join(f"{b.room_id}" for b in req.bookings.all())
        rows.append(
            {
                "course": f"{req.course_id} — {req.course_name}",
                "when": req.slot_text,
                "rooms": rooms,
                "exam_type": req.get_exam_type_display(),
                "sort": (req.exam_date, req.slot),
            }
        )
    rows.sort(key=lambda r: r["sort"])
    return rows
