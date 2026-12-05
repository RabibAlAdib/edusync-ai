"""
python manage.py find_exam_slots --offering 2026-3-CSE203 --from 2026-12-06 --to 2026-12-17
python manage.py find_exam_slots --prefix CSE --from 2026-12-06 --to 2026-12-17 [--book]
python manage.py find_exam_slots --all --from 2026-12-06 --to 2026-12-17

Runs the exam slot finder on the imported timetable and prints the answer.
With --prefix it checks every offered course whose id starts with that text
(for example CSE), which is also how the project measures how often a common
free slot exists and how long one search takes.

--book approves each result one after another (as a scheduling agent would),
so later courses see the exams already booked. The validator runs on every
booking. Nothing is written without --book.
"""

from __future__ import annotations

import datetime as dt
import time

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from scheduler import exam_requests
from scheduler.exam_models import ExamRoomRequest
from scheduler.validator import validate_all_bookings
from university_data.models import UniversityOffering


class Command(BaseCommand):
    help = "Find a common free exam slot and room for one course, or for every course with a prefix."

    def add_arguments(self, parser):
        parser.add_argument("--offering", help="Offered_Course_Id, for example 2026-3-CSE203")
        parser.add_argument("--prefix", help="Course id prefix, for example CSE")
        parser.add_argument("--all", action="store_true", help="Every offered course in the timetable.")
        parser.add_argument("--from", dest="start", required=True, help="First date, YYYY-MM-DD")
        parser.add_argument("--to", dest="end", required=True, help="Last date, YYYY-MM-DD")
        parser.add_argument("--book", action="store_true", help="Approve and save each result.")
        parser.add_argument("--agent", default=None, help="Username to record as the approving agent.")

    def handle(self, *args, **opts):
        start = dt.date.fromisoformat(opts["start"])
        end = dt.date.fromisoformat(opts["end"])
        offerings = UniversityOffering.objects.select_related("course").order_by("offered_course_id")
        if opts["offering"]:
            offerings = offerings.filter(pk=opts["offering"])
        elif opts["prefix"]:
            offerings = offerings.filter(course__course_id__startswith=opts["prefix"])
        elif not opts["all"]:
            raise CommandError("Give --offering, --prefix or --all.")
        if not offerings.exists():
            raise CommandError("No offered course matches.")

        agent = None
        if opts["book"]:
            User = get_user_model()
            agent = User.objects.filter(username=opts["agent"]).first() if opts["agent"] else None
            agent = agent or User.objects.filter(is_superuser=True).first()
            if agent is None:
                raise CommandError("--book needs a user. Create a superuser or pass --agent.")

        found = regular = reserved = missing = booked = 0
        timings = []
        for offering in offerings:
            began = time.perf_counter()
            if opts["book"]:
                req = exam_requests.submit_request(
                    agent, offering, [], ExamRoomRequest.ExamType.MIDTERM, start, end
                )
                if req.status == ExamRoomRequest.Status.SUBMITTED:
                    outcome = exam_requests.approve_request(req.pk, agent)
                    booked += int(outcome.ok)
                result, meta = None, {"student_count": req.student_count}
                best_text = (
                    req.slot_text
                    + " "
                    + ", ".join(r["room_no"] for r in (req.suggestion[0]["rooms"] if req.suggestion else []))
                )
                has_best, phase = bool(req.exam_date), req.phase
                note = req.checker_note
            else:
                result, meta = exam_requests.run_checker(offering, None, start, end)
                best = result.best
                has_best = best is not None
                phase = best.phase if best else ""
                best_text = (
                    f"{best.exam_date:%a %d %b} {best.slot} {', '.join(best.room_numbers)}" if best else "-"
                )
                note = result.explain()
            timings.append(time.perf_counter() - began)
            found += int(has_best)
            regular += int(phase == "regular")
            reserved += int(phase == "reserved")
            missing += int(not has_best)
            self.stdout.write(
                f"{offering.offered_course_id:<22} {meta['student_count']:>4} students  "
                f"{best_text if has_best else 'NO SLOT: ' + note}"
            )

        total = len(timings)
        self.stdout.write("")
        self.stdout.write(
            f"{total} course(s): {found} with a slot ({regular} regular ST/MW, {reserved} reserved AR), "
            f"{missing} without."
        )
        self.stdout.write(
            f"Time per course: average {sum(timings) / total * 1000:.0f} ms, "
            f"slowest {max(timings) * 1000:.0f} ms."
        )
        if opts["book"]:
            report = validate_all_bookings()
            self.stdout.write(f"Booked {booked}. Validator problems after booking: {len(report)}.")
