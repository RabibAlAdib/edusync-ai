"""
scheduler.solver — the Week 9 CP-SAT solve (Scheduler Spec §7, FR-061).

Per Custom Instruction.md's design rules:

  Rule 1: schedule facts (dates, times, rooms) come from database lookups,
  never from the model's memory — every candidate room/slot here comes
  from a real queryset, nothing is ever invented.

  Rule 2: the schedule is produced by a constraint solver (OR-Tools
  CP-SAT); the language model only parses constraints (not built this
  pass — ExamConstraint's structured fields are filled by the Faculty
  form directly, so there is nothing free-text to parse yet unless
  `free_text_notes` is used instead of the structured fields, which Week
  9 does not attempt) and explains conflicts. `_explain_conflict()` below
  is the one place an LLM call happens, and it only ever turns a
  conflict this module already found into a readable sentence — it is
  never asked to pick a room, a slot, or to decide who moves.

What's modeled as a HARD constraint (CP-SAT constraint the model cannot
violate) vs SOFT (a weighted penalty term in the objective, so the
solver always returns *something* rather than declaring the whole
period infeasible over one bad pairing):

  HARD — H1 (one event per room per slot), H8 (a locked PublishedSchedule
  entry is pre-occupied input, never a variable). Both are physically
  non-negotiable: two exams cannot sit in the same room at the same time,
  and a published, locked entry cannot silently move underneath someone
  who already has it on their own calendar.

  PRE-SOLVE DOMAIN FILTER (not a CP-SAT constraint at all — a candidate
  room/slot is simply excluded before the model is built) — H2 (room
  capacity), H4 (required room type), H5/H6 (blackout slots), and the
  Faculty's own `preferred_dates` when given (treated as the candidate
  set, not a mere preference, per the Spec's "list of candidates"
  wording). If this leaves a constraint with an empty domain, it is
  reported as unsolvable *before* the solver runs — one badly-specified
  exam never makes the whole period infeasible for everyone else.

  SOFT (weighted, in the objective; a violation is accepted and reported
  in ConflictReport, never silently dropped) — H3 (no student or faculty
  double-booked at one slot: modeled soft, not hard, precisely so the
  solver can still place every course even when a real clash is
  unavoidable, and flag it rather than leave a course unscheduled), S1
  (home-building preference), S2 (faculty: at most one exam per day),
  S4 (minimize wasted room capacity), S5 (honor a Faculty's preferred
  time slot).

  Deliberately NOT implemented this pass, stated per Custom
  Instruction.md's "say so in one line" rule rather than silently
  skipped: H7 (locked consecutive-slot duration — ExamConstraint has one
  TimeSlot per exam, not a duration, so there is nothing multi-slot to
  lock); S3 (large-exam-early), S6 (one building per faculty per day),
  and S7 (match last semester's pattern) — all three need
  HistoricalDataset actually parsed into benchmark weights, and
  Week 8/9 only ever built the *file intake* for that (HistoricalDataset
  .parsed stays False; no batch job reads it yet). Equipment-level H4
  matching (`equipment_flags` beyond `required_room_type`) is likewise
  not filtered — ExamConstraint has no per-exam equipment list to match
  against yet.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from django.db import transaction
from django.utils import timezone

# Imported lazily because the solver's native extension is not available on
# every deployment host.  Keeping this import out of module scope lets the
# Django app and the rest of the scheduler remain usable.
cp_model = None

from accounts.models import AuditLog
from courses.models import Course, CourseCatalogEntry, Enrollment
from llm.services import LLMNotConfiguredError, generate_text
from university_data.models import UniversityStudentEnrollment

from .models import (
    BlackoutPeriod,
    ConflictReport,
    ExamConstraint,
    PublishedSchedule,
    Room,
    SolverRun,
    TimeSlot,
)
from .signals import schedule_published

# Soft-constraint penalty weights. Relative size matters more than the
# absolute numbers: a real clash (W_CLASH) must always outweigh any
# number of merely-inconvenient placements, so the solver only accepts
# one when every clash-free option is worse on every other soft term
# combined, which in practice means "there genuinely was no clash-free
# option left."
W_CLASH = 1000
W_FACULTY_DAY_OVERFLOW = 50
W_HOME_BUILDING = 5
W_PREFERRED_SLOT = 8
W_WASTED_CAPACITY = 1

SOLVE_TIME_LIMIT_SECONDS = 20.0


@dataclass
class _Candidate:
    constraint: ExamConstraint
    room_ids: list[int]
    slot_ids: list[int]


def _candidate_rooms(constraint: ExamConstraint) -> list[Room]:
    """H2 (capacity), H4 (room type) — domain filter, not a CP-SAT constraint."""
    qs = Room.objects.filter(status=Room.Status.ACTIVE, capacity__gte=constraint.min_capacity)
    if constraint.required_room_type:
        qs = qs.filter(room_type=constraint.required_room_type)
    return list(qs.select_related("floor__building"))


def _candidate_slots(
    constraint: ExamConstraint, all_slots: list[TimeSlot], blackout_keys: set
) -> list[TimeSlot]:
    """H5/H6 (blackout) and the Faculty's own preferred_dates — domain filter."""
    preferred_dates = set(constraint.preferred_dates or [])
    out = []
    for slot in all_slots:
        if (slot.pk, None) in blackout_keys or (slot.pk, slot.pk) in blackout_keys:
            continue
        if preferred_dates and slot.date.isoformat() not in preferred_dates:
            continue
        out.append(slot)
    return out


def _blackout_keys(exam_period: str) -> set:
    """
    A set of (slot_pk, scope) pairs for O(1) lookup: (slot.pk, None) means
    "this whole date is blacked out, slot included"; (slot.pk, slot.pk)
    means "this exact slot is blacked out."
    """
    keys = set()
    whole_day_dates = set(
        BlackoutPeriod.objects.filter(exam_period=exam_period, time_slot__isnull=True).values_list(
            "date", flat=True
        )
    )
    specific_slot_ids = set(
        BlackoutPeriod.objects.filter(exam_period=exam_period, time_slot__isnull=False).values_list(
            "time_slot_id", flat=True
        )
    )
    for slot in TimeSlot.objects.filter(exam_period=exam_period):
        if slot.date in whole_day_dates:
            keys.add((slot.pk, None))
        if slot.pk in specific_slot_ids:
            keys.add((slot.pk, slot.pk))
    return keys


def _shared_student_pairs(constraints: list[ExamConstraint]) -> set[tuple[int, int]]:
    """
    Real H3 data: which pairs of constraints (by pk) are for courses that
    share at least one enrolled student. Pulled from courses.Enrollment —
    never guessed.
    """
    students_by_constraint: dict[int, set[int]] = {}
    for constraint in constraints:
        if constraint.course_id:
            student_ids = Enrollment.objects.filter(course_id=constraint.course_id).values_list(
                "student_id", flat=True
            )
        else:
            student_ids = UniversityStudentEnrollment.objects.filter(
                course_id=constraint.catalog_course_id
            ).values_list("student__user_id", flat=True)
        students_by_constraint[constraint.pk] = set(student_ids)

    pairs = set()
    for i, c1 in enumerate(constraints):
        for c2 in constraints[i + 1 :]:
            if _course_key(c1) == _course_key(c2):
                continue
            s1 = students_by_constraint[c1.pk]
            s2 = students_by_constraint[c2.pk]
            if s1 & s2:
                pairs.add((c1.pk, c2.pk))
    return pairs


def _course_key(constraint: ExamConstraint) -> tuple[str, int | str]:
    if constraint.course_id:
        return "course", constraint.course_id
    return "catalog", constraint.catalog_course_id


def _course_fields(course, field_name: str = "course") -> dict:
    if isinstance(course, CourseCatalogEntry):
        return {f"catalog_{field_name}": course}
    return {field_name: course}


def _explain_conflict(summary_text: str) -> str:
    """
    Custom Instruction.md rule #2: the LLM only explains a conflict this
    module already found — it never decides a placement. Falls back to
    the plain template sentence (still fully usable) when no key is
    configured, same pattern chat/services.py already uses throughout.
    """
    try:
        result = generate_text(
            f"In one plain sentence, explain this exam-scheduling conflict to an "
            f"administrator and suggest one concrete next step. Do not invent any "
            f"fact not in this description. Conflict: {summary_text}"
        )
        return result.text
    except LLMNotConfiguredError:
        return summary_text


@transaction.atomic
def run_solver(exam_period: str, *, triggered_by) -> SolverRun:
    """
    Solve every `queued_for_solve` ExamConstraint for one exam period.

    Re-runnable: a prior run's *draft* (is_locked=False) PublishedSchedule
    rows for this exam period are cleared and re-derived; any *locked*
    (is_locked=True, H8) rows are left untouched and pre-occupy their
    room/slot for this run, same as for the very first run.
    """
    run_id = uuid.uuid4().hex[:16]
    run = SolverRun.objects.create(run_id=run_id, exam_period=exam_period, triggered_by=triggered_by)

    global cp_model
    if cp_model is None:
        try:
            from ortools.sat.python import cp_model as ortools_cp_model

            cp_model = ortools_cp_model
        except (ImportError, OSError) as exc:
            run.status = SolverRun.Status.FAILED
            run.finished_at = timezone.now()
            run.summary = (
                "The scheduling engine is unavailable on this host: "
                f"{type(exc).__name__}: {exc}"
            )
            run.save(update_fields=["status", "finished_at", "summary"])
            AuditLog.objects.create(
                actor=triggered_by,
                action="scheduler.run_solver",
                target_type="SolverRun",
                target_id=str(run.pk),
                detail={"exam_period": exam_period, "status": "failed", "reason": "solver_unavailable"},
            )
            return run

    constraints = list(
        ExamConstraint.objects.filter(
            status=ExamConstraint.Status.QUEUED_FOR_SOLVE, exam_period=exam_period
        ).select_related("course", "submitted_by", "preferred_time_slot", "preferred_building")
    )
    run.considered_count = len(constraints)

    # Clear this period's stale drafts (a re-solve supersedes them); keep locked rows (H8).
    PublishedSchedule.objects.filter(
        time_slot__exam_period=exam_period, is_locked=False
    ).delete()
    locked_cells = set(
        PublishedSchedule.objects.filter(time_slot__exam_period=exam_period, is_locked=True).values_list(
            "room_id", "time_slot_id"
        )
    )

    all_slots = list(TimeSlot.objects.filter(exam_period=exam_period))
    blackout_keys = _blackout_keys(exam_period)

    candidates: list[_Candidate] = []
    unsolvable: list[ExamConstraint] = []
    for c in constraints:
        rooms = _candidate_rooms(c)
        slots = _candidate_slots(c, all_slots, blackout_keys)
        if not rooms or not slots:
            unsolvable.append(c)
            reason = (
                f"{c.course_code}: no active room meets the required capacity/type."
                if not rooms
                else f"{c.course_code}: no available slot matches the requested exam period/dates."
            )
            ConflictReport.objects.create(
                run_id=run_id,
                solver_run=run,
                **_course_fields(c.course_entry, "course_a"),
                reason="Unsolvable before the solver ran",
                suggested_fix_text=_explain_conflict(reason),
            )
        else:
            candidates.append(
                _Candidate(constraint=c, room_ids=[r.pk for r in rooms], slot_ids=[s.pk for s in slots])
            )

    scheduled: list[ExamConstraint] = []
    conflict_count = 0
    objective_value = None

    if candidates:
        model = cp_model.CpModel()
        rooms_by_id = {r.pk: r for r in Room.objects.filter(status=Room.Status.ACTIVE)}
        slots_by_id = {s.pk: s for s in all_slots}

        assign: dict[tuple[int, int, int], cp_model.IntVar] = {}
        slot_assigned: dict[tuple[int, int], cp_model.IntVar] = {}

        for cand in candidates:
            c_pk = cand.constraint.pk
            per_constraint_vars = []
            for r_id in cand.room_ids:
                for s_id in cand.slot_ids:
                    if (r_id, s_id) in locked_cells:
                        continue  # H8 — never offer an already-locked cell as a candidate at all.
                    v = model.NewBoolVar(f"assign_{c_pk}_{r_id}_{s_id}")
                    assign[(c_pk, r_id, s_id)] = v
                    per_constraint_vars.append(v)
            if not per_constraint_vars:
                # Every candidate cell this constraint could use is already locked by H8.
                unsolvable.append(cand.constraint)
                ConflictReport.objects.create(
                    run_id=run_id,
                    solver_run=run,
                    **_course_fields(cand.constraint.course_entry, "course_a"),
                    reason="Unsolvable before the solver ran",
                    suggested_fix_text=_explain_conflict(
                        f"{cand.constraint.course_code}: every matching room/slot is already locked "
                        "by a published entry."
                    ),
                )
                continue
            model.AddExactlyOne(per_constraint_vars)
            for s_id in cand.slot_ids:
                vars_for_slot = [
                    assign[(c_pk, r_id, s_id)]
                    for r_id in cand.room_ids
                    if (c_pk, r_id, s_id) in assign
                ]
                if not vars_for_slot:
                    continue
                sa = model.NewBoolVar(f"slot_assigned_{c_pk}_{s_id}")
                model.Add(sum(vars_for_slot) == sa)
                slot_assigned[(c_pk, s_id)] = sa

        solvable = [c for c in candidates if any(k[0] == c.constraint.pk for k in assign)]

        # H1 — at most one event in any (room, slot) cell, counting only the
        # candidates still actually in the model.
        cells: dict[tuple[int, int], list] = {}
        for (c_pk, r_id, s_id), v in assign.items():
            cells.setdefault((r_id, s_id), []).append(v)
        for vs in cells.values():
            if len(vs) > 1:
                model.Add(sum(vs) <= 1)

        objective_terms = []

        # S4 — minimize wasted room capacity.
        for (c_pk, r_id, s_id), v in assign.items():
            waste = rooms_by_id[r_id].capacity - next(
                cand.constraint.min_capacity for cand in solvable if cand.constraint.pk == c_pk
            )
            if waste:
                objective_terms.append(W_WASTED_CAPACITY * waste * v)

        # S1 — home-building preference.
        for cand in solvable:
            c_pk = cand.constraint.pk
            pref_building_id = cand.constraint.preferred_building_id
            if not pref_building_id:
                continue
            in_pref = [
                assign[(c_pk, r_id, s_id)]
                for r_id in cand.room_ids
                for s_id in cand.slot_ids
                if (c_pk, r_id, s_id) in assign and rooms_by_id[r_id].floor.building_id == pref_building_id
            ]
            if in_pref:
                objective_terms.append(W_HOME_BUILDING * (1 - sum(in_pref)))

        # S5 — honor the Faculty's preferred time slot.
        for cand in solvable:
            c_pk = cand.constraint.pk
            pref_slot_id = cand.constraint.preferred_time_slot_id
            if not pref_slot_id or (c_pk, pref_slot_id) not in slot_assigned:
                continue
            objective_terms.append(W_PREFERRED_SLOT * (1 - slot_assigned[(c_pk, pref_slot_id)]))

        # S2 — at most one exam per day per faculty (soft overflow).
        by_faculty_day: dict[tuple[int, object], list] = {}
        for cand in solvable:
            c_pk = cand.constraint.pk
            faculty_id = cand.constraint.submitted_by_id
            for s_id in cand.slot_ids:
                if (c_pk, s_id) not in slot_assigned:
                    continue
                day = slots_by_id[s_id].date
                by_faculty_day.setdefault((faculty_id, day), []).append(slot_assigned[(c_pk, s_id)])
        for key, vs in by_faculty_day.items():
            if len(vs) < 2:
                continue
            overflow = model.NewIntVar(0, len(vs), f"overflow_{key}")
            model.Add(sum(vs) - 1 <= overflow)
            objective_terms.append(W_FACULTY_DAY_OVERFLOW * overflow)

        # H3, modeled SOFT — see module docstring for why this is a
        # weighted penalty rather than a hard constraint.
        clash_pairs = _shared_student_pairs([c.constraint for c in solvable])
        by_owner: dict[int, list] = {}
        for cand in solvable:
            by_owner.setdefault(cand.constraint.submitted_by_id, []).append(cand)
        for vs in by_owner.values():
            for i, c1 in enumerate(vs):
                for c2 in vs[i + 1 :]:
                    clash_pairs.add((c1.constraint.pk, c2.constraint.pk))

        clash_terms = []
        for pk1, pk2 in clash_pairs:
            common_slots = {s for (cp, s) in slot_assigned if cp == pk1} & {
                s for (cp, s) in slot_assigned if cp == pk2
            }
            for s_id in common_slots:
                both = model.NewBoolVar(f"clash_{pk1}_{pk2}_{s_id}")
                v1, v2 = slot_assigned[(pk1, s_id)], slot_assigned[(pk2, s_id)]
                model.AddBoolAnd([v1, v2]).OnlyEnforceIf(both)
                model.AddBoolOr([v1.Not(), v2.Not()]).OnlyEnforceIf(both.Not())
                clash_terms.append((pk1, pk2, both))
        for pk1, pk2, both in clash_terms:
            objective_terms.append(W_CLASH * both)

        if objective_terms:
            model.Minimize(sum(objective_terms))

        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = SOLVE_TIME_LIMIT_SECONDS
        status = solver.Solve(model)

        if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            objective_value = solver.ObjectiveValue() if objective_terms else 0.0
            for cand in solvable:
                c_pk = cand.constraint.pk
                for r_id in cand.room_ids:
                    for s_id in cand.slot_ids:
                        key = (c_pk, r_id, s_id)
                        if key in assign and solver.Value(assign[key]) == 1:
                            PublishedSchedule.objects.create(
                                **_course_fields(cand.constraint.course_entry),
                                room_id=r_id,
                                time_slot_id=s_id,
                                source_constraint=cand.constraint,
                                solver_run=run,
                                is_locked=False,
                            )
                            cand.constraint.status = ExamConstraint.Status.SOLVED_PENDING_PUBLISH
                            cand.constraint.save(update_fields=["status", "updated_at"])
                            scheduled.append(cand.constraint)
            # Report every clash the solver actually accepted.
            for pk1, pk2, both in clash_terms:
                if solver.Value(both) == 1:
                    c1 = next(cand.constraint for cand in solvable if cand.constraint.pk == pk1)
                    c2 = next(cand.constraint for cand in solvable if cand.constraint.pk == pk2)
                    reason = (
                        f"{c1.course_code} and {c2.course_code} were both placed in the same time "
                        "slot — they share an instructor or at least one enrolled student."
                    )
                    ConflictReport.objects.create(
                        run_id=run_id,
                        solver_run=run,
                        **_course_fields(c1.course_entry, "course_a"),
                        **_course_fields(c2.course_entry, "course_b"),
                        reason="Same instructor/student at the same slot (H3)",
                        suggested_fix_text=_explain_conflict(reason),
                    )
                    conflict_count += 1
        else:
            # The model itself came back infeasible (can happen if H1's
            # room/slot cells are simply outnumbered by constraints) — every
            # candidate constraint is reported rather than silently dropped.
            for cand in solvable:
                unsolvable.append(cand.constraint)
                ConflictReport.objects.create(
                    run_id=run_id,
                    solver_run=run,
                    **_course_fields(cand.constraint.course_entry, "course_a"),
                    reason="No feasible placement found in this run",
                    suggested_fix_text=_explain_conflict(
                        f"{cand.constraint.course_code}: the solver could not fit this exam "
                        "anywhere without doubling up a room/slot (H1) — there are likely more "
                        "exams than available room-slot cells this period."
                    ),
                )

    run.status = SolverRun.Status.COMPLETED
    run.scheduled_count = len(scheduled)
    run.unsolvable_count = len(unsolvable)
    run.conflict_count = conflict_count
    run.objective_value = objective_value
    run.finished_at = timezone.now()
    run.summary = (
        f"{len(scheduled)} of {run.considered_count} exam constraints placed; "
        f"{len(unsolvable)} unsolvable before the solver ran or in this run; "
        f"{conflict_count} accepted placement(s) carry a flagged soft conflict."
    )
    run.save()

    AuditLog.objects.create(
        actor=triggered_by,
        action="scheduler.run_solver",
        target_type="SolverRun",
        target_id=str(run.pk),
        detail={
            "exam_period": exam_period,
            "scheduled": len(scheduled),
            "unsolvable": len(unsolvable),
            "conflicts": conflict_count,
        },
    )
    return run


@transaction.atomic
def publish_exam_period(exam_period: str, *, published_by) -> int:
    """
    The Admin's "Publish Final Exam Routine" action (Spec §7 step 8 —
    H8). Locks every draft PublishedSchedule row for this exam period
    and advances its ExamConstraint to SCHEDULED. Returns how many rows
    were locked.
    """
    qs = PublishedSchedule.objects.filter(time_slot__exam_period=exam_period, is_locked=False)
    entries = list(qs.select_related("course", "catalog_course", "source_constraint", "time_slot"))
    count = len(entries)
    now = timezone.now()
    qs.update(is_locked=True, published_by=published_by, published_at=now)
    ExamConstraint.objects.filter(
        exam_period=exam_period,
        status=ExamConstraint.Status.SOLVED_PENDING_PUBLISH,
    ).update(status=ExamConstraint.Status.SCHEDULED)
    AuditLog.objects.create(
        actor=published_by,
        action="scheduler.publish_exam_period",
        target_type="PublishedSchedule",
        target_id=exam_period,
        detail={"locked_count": count},
    )
    # Fired only once this whole transaction actually commits (Week 10) —
    # never inside it, so a notification can never point at a
    # PublishedSchedule row that then failed to persist.
    for entry in entries:
        transaction.on_commit(
            lambda course=entry.course_entry, constraint=entry.source_constraint, time_slot=entry.time_slot:
            schedule_published.send(
                sender=None, course=course, constraint=constraint, time_slot=time_slot
            )
        )
    return count
