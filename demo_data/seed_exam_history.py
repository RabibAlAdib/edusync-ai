from __future__ import annotations

import datetime as dt

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from accounts.models import Department
from scheduler import exam_requests
from scheduler.exam_models import ExamRoomRequest
from scheduler.models import (
    ConflictReport,
    ExamConstraint,
    PublishedSchedule,
    Room,
    SchedulingAgentAssignment,
    SolverRun,
    TimeSlot,
)
from university_data.models import (
    FacultyCourseAssignment,
    UniversityFaculty,
    UniversityOffering,
    UniversityProgram,
    UniversityStudent,
    UniversityDepartment,
)

class DemoDataError(Exception):
    """Raised when the configured database cannot support the demo fixtures."""


DEMO_PREFIX = "DEMO DATA:"
HISTORY_PERIOD_BEFORE = "DEMO-HISTORY-BEFORE"
HISTORY_PERIOD_AFTER = "DEMO-HISTORY-AFTER"
HISTORY_PERIOD_CAPACITY = "DEMO-HISTORY-CAPACITY"


def _demo_user(username, *, role, department, first_name, last_name, email, password):
    User = get_user_model()
    user = User.objects.filter(username=username).first()
    if user is None:
        user = User(
            username=username,
            role=role,
            department=department,
            first_name=first_name,
            last_name=last_name,
            email=email,
            is_active=True,
        )
        user.set_password(password)
        user.save()
    else:
        user.role = role
        user.department = department
        user.first_name = first_name
        user.last_name = last_name
        user.email = email
        user.is_active = True
        user.save(update_fields=["role", "department", "first_name", "last_name", "email", "is_active"])
    return user


def _ensure_constraint(
    *, faculty, course, period, status, date, marker, reviewer, min_capacity
):
    constraint = ExamConstraint.objects.filter(
        submitted_by=faculty, free_text_notes=marker
    ).first()
    if constraint is None:
        constraint = ExamConstraint.objects.create(
            catalog_course=course,
            submitted_by=faculty,
            exam_period=period,
            preferred_dates=[date.isoformat()],
            min_capacity=min_capacity,
            free_text_notes=marker,
            status=status,
            reviewed_by=reviewer,
            reviewed_at=timezone.now() - dt.timedelta(days=20),
            agent_note=(
                f"{DEMO_PREFIX} Review example only; do not treat as a live submission."
                if status == ExamConstraint.Status.RETURNED_FOR_CORRECTION
                else ""
            ),
        )
    else:
        constraint.catalog_course = course
        constraint.exam_period = period
        constraint.preferred_dates = [date.isoformat()]
        constraint.min_capacity = min_capacity
        constraint.save(
            update_fields=[
                "catalog_course",
                "exam_period",
                "preferred_dates",
                "min_capacity",
            ]
        )
    return constraint


def _ensure_run(*, run_id, period, admin, created_at, summary, **counts):
    defaults = {
        "exam_period": period,
        "triggered_by": admin,
        "status": SolverRun.Status.COMPLETED,
        "summary": summary,
        **counts,
    }
    run, created = SolverRun.objects.get_or_create(
        run_id=run_id,
        defaults=defaults,
    )
    if created:
        SolverRun.objects.filter(pk=run.pk).update(
            triggered_at=created_at,
            finished_at=created_at + dt.timedelta(minutes=2),
        )
    else:
        changed = []
        for field, value in defaults.items():
            if getattr(run, field) != value:
                setattr(run, field, value)
                changed.append(field)
        if changed:
            run.save(update_fields=changed)
    return run


def _ensure_demo_request(*, faculty, offering, scenario, exam_type, start, end, created_at):
    marker = f"{DEMO_PREFIX} {scenario}."
    request = ExamRoomRequest.objects.filter(
        requested_by=faculty, checker_note__startswith=marker
    ).first()
    if request is not None:
        return request

    request = exam_requests.submit_request(
        faculty, offering, [], exam_type, start, end
    )
    request.checker_note = f"{marker} {request.checker_note}"
    request.save(update_fields=["checker_note"])
    ExamRoomRequest.objects.filter(pk=request.pk).update(created_at=created_at)
    return request


def _ensure_conflict(*, run, course_a, course_b, reason, suggested_fix, resolved, action, created_at):
    report, created = ConflictReport.objects.get_or_create(
        run_id=run.run_id,
        catalog_course_a=course_a,
        catalog_course_b=course_b,
        reason=reason,
        defaults={
            "solver_run": run,
            "suggested_fix_text": f"{DEMO_PREFIX} {suggested_fix}",
            "resolved": resolved,
            "resolution_action": action,
        },
    )
    if created:
        ConflictReport.objects.filter(pk=report.pk).update(created_at=created_at)
    elif report.suggested_fix_text != f"{DEMO_PREFIX} {suggested_fix}":
        report.suggested_fix_text = f"{DEMO_PREFIX} {suggested_fix}"
        report.save(update_fields=["suggested_fix_text"])
    return report


def _ensure_placement(*, course, room, time_slot, constraint, run, admin, locked, created_at):
    placement, _ = PublishedSchedule.objects.get_or_create(
        catalog_course=course,
        room=room,
        time_slot=time_slot,
        defaults={
            "source_constraint": constraint,
            "solver_run": run,
            "is_locked": locked,
            "published_by": admin if locked else None,
            "published_at": created_at if locked else None,
            "created_at": created_at,
        },
    )
    return placement


@transaction.atomic
def load_demo_exam_history():
    """Create tagged demo accounts and exam-history examples without touching real records."""
    User = get_user_model()
    password = getattr(settings, "DEMO_LOGIN_PASSWORD", "")
    if not password:
        raise DemoDataError(
            "DEMO_LOGIN_PASSWORD must be configured before creating demo accounts."
        )

    today = timezone.localdate()
    program = (
        UniversityProgram.objects.select_related("department", "school")
        .order_by("program_code")
        .first()
    )
    if program is None:
        raise DemoDataError("No university program exists; import the university dataset first.")

    offers = (
        UniversityOffering.objects.filter(
            total_enrolled__gt=0,
            sections__isnull=False,
            student_enrollments__isnull=False,
        )
        .select_related("course", "course__department")
        .order_by("-year", "-semester_no", "offered_course_id")
        .distinct()
    )
    if program.department_id:
        department_offers = offers.filter(course__department__code=program.department.code)
        if department_offers.values("course_id").distinct().count() >= 3:
            offers = department_offers

    selected_offerings = []
    selected_course_ids = set()
    for offering in offers:
        if offering.course_id not in selected_course_ids:
            selected_offerings.append(offering)
            selected_course_ids.add(offering.course_id)
        if len(selected_offerings) == 3:
            break
    if len(selected_offerings) < 3:
        raise DemoDataError(
            "At least three offerings with enrolled students are required for demo history."
        )

    request_start = today + dt.timedelta(days=1)
    request_end = today + dt.timedelta(days=14)
    approved_offering = selected_offerings[0]
    for candidate in selected_offerings:
        result, _ = exam_requests.run_checker(
            candidate, [], request_start, request_end
        )
        if result.options:
            approved_offering = candidate
            break

    academic_department = UniversityDepartment.objects.filter(
        code=program.department.code
    ).first()
    if academic_department is None:
        raise DemoDataError(
            "The selected program has no matching university department."
        )

    account_department, _ = Department.objects.get_or_create(
        code="DEMO",
        defaults={"name": "Demo & Testing"},
    )
    admin = _demo_user(
        "demo_admin",
        role=User.Role.ADMIN,
        department=account_department,
        first_name="Demo",
        last_name="Administrator",
        email="demo.admin@example.invalid",
        password=password,
    )
    faculty_user = _demo_user(
        "demo_faculty",
        role=User.Role.FACULTY,
        department=account_department,
        first_name="Demo",
        last_name="Faculty",
        email="demo.faculty@example.invalid",
        password=password,
    )
    agent = _demo_user(
        "demo_agent",
        role=User.Role.FACULTY,
        department=account_department,
        first_name="Demo",
        last_name="Scheduling Agent",
        email="demo.agent@example.invalid",
        password=password,
    )

    faculty_profile, _ = UniversityFaculty.objects.update_or_create(
        faculty_id="DEMO-F01",
        defaults={
            "user": faculty_user,
            "school": program.school,
            "name": "Demo Faculty Member",
            "designation": "Senior Lecturer (Demo)",
            "room_no": "DEMO-01",
            "email": faculty_user.email,
            "department": academic_department,
            "origin": "demo_data",
        },
    )
    max_position = (
        FacultyCourseAssignment.objects.filter(faculty=faculty_profile)
        .order_by("-position")
        .values_list("position", flat=True)
        .first()
        or 0
    )
    for offset, offering in enumerate(selected_offerings, start=1):
        FacultyCourseAssignment.objects.get_or_create(
            faculty=faculty_profile,
            course=offering.course,
            defaults={"position": max_position + offset},
        )

    for index, (student_id, first_name, last_name, cgpa, credits) in enumerate(
        [
            ("DEMO-STU-01", "Avery", "Sample", "3.72", 72),
            ("DEMO-STU-02", "Jordan", "Example", "3.41", 54),
        ],
        start=1,
    ):
        student_user = _demo_user(
            f"demo_student_{index}",
            role=User.Role.STUDENT,
            department=account_department,
            first_name=first_name,
            last_name=last_name,
            email=f"demo.student{index}@example.invalid",
            password=password,
        )
        UniversityStudent.objects.update_or_create(
            student_id=student_id,
            defaults={
                "user": student_user,
                "name": f"{first_name} {last_name} (Demo)",
                "department": program.department,
                "school": program.school,
                "completed_credit": credits,
                "joining_date": today - dt.timedelta(days=365 * 2),
                "advisor_faculty": faculty_profile,
                "cgpa": cgpa,
                "semester_count": max(1, min(8, credits // 15)),
                "year": max(1, min(4, credits // 30 + 1)),
                "current_semester": [],
                "program": program,
                "current_term": "Demo profile (no live enrollments)",
                "current_credit": 0,
                "admission_term": "Demo admission term",
            },
        )

    SchedulingAgentAssignment.objects.get_or_create(
        faculty=faculty_user,
        agent=agent,
        active=True,
        defaults={"assigned_by": admin},
    )

    active_rooms = list(
        Room.objects.filter(status=Room.Status.ACTIVE).order_by("capacity", "room_number")[:3]
    )
    if len(active_rooms) < 2:
        raise DemoDataError("At least two active scheduler rooms are required for demo history.")
    largest_room_capacity = (
        Room.objects.filter(status=Room.Status.ACTIVE)
        .order_by("-capacity")
        .values_list("capacity", flat=True)
        .first()
    )
    if largest_room_capacity is None:
        raise DemoDataError("No active scheduler room is available for demo history.")

    before_date = today - dt.timedelta(days=21)
    after_date_a = today - dt.timedelta(days=14)
    after_date_b = today - dt.timedelta(days=13)
    before_slot, _ = TimeSlot.objects.get_or_create(
        exam_period=HISTORY_PERIOD_BEFORE,
        slot_index=1,
        defaults={
            "date": before_date,
            "start_time": dt.time(9, 0),
            "end_time": dt.time(12, 0),
        },
    )
    after_slot_a, _ = TimeSlot.objects.get_or_create(
        exam_period=HISTORY_PERIOD_AFTER,
        slot_index=1,
        defaults={
            "date": after_date_a,
            "start_time": dt.time(9, 0),
            "end_time": dt.time(12, 0),
        },
    )
    after_slot_b, _ = TimeSlot.objects.get_or_create(
        exam_period=HISTORY_PERIOD_AFTER,
        slot_index=2,
        defaults={
            "date": after_date_b,
            "start_time": dt.time(9, 0),
            "end_time": dt.time(12, 0),
        },
    )

    old_history = timezone.now() - dt.timedelta(days=28)
    constraint_a = _ensure_constraint(
        faculty=faculty_user,
        course=selected_offerings[0].course,
        period=HISTORY_PERIOD_BEFORE,
        status=ExamConstraint.Status.SCHEDULED,
        date=before_date,
        marker=f"{DEMO_PREFIX} Constraint: initial shared-instructor placement.",
        reviewer=agent,
        min_capacity=selected_offerings[0].total_enrolled,
    )
    constraint_b = _ensure_constraint(
        faculty=faculty_user,
        course=selected_offerings[1].course,
        period=HISTORY_PERIOD_BEFORE,
        status=ExamConstraint.Status.SCHEDULED,
        date=before_date,
        marker=f"{DEMO_PREFIX} Constraint: rescheduled to resolve shared-instructor clash.",
        reviewer=agent,
        min_capacity=selected_offerings[1].total_enrolled,
    )
    capacity_constraint = _ensure_constraint(
        faculty=faculty_user,
        course=selected_offerings[2].course,
        period=HISTORY_PERIOD_CAPACITY,
        status=ExamConstraint.Status.RETURNED_FOR_CORRECTION,
        date=before_date,
        marker=f"{DEMO_PREFIX} Constraint: required capacity exceeds available rooms.",
        reviewer=agent,
        min_capacity=largest_room_capacity + 1,
    )
    for constraint in (constraint_a, constraint_b, capacity_constraint):
        ExamConstraint.objects.filter(pk=constraint.pk).update(
            created_at=old_history,
            updated_at=old_history,
        )

    before_run = _ensure_run(
        run_id="DEMO-SNAPSHOT-BEFORE",
        period=HISTORY_PERIOD_BEFORE,
        admin=admin,
        created_at=old_history,
        status=SolverRun.Status.COMPLETED,
        considered_count=2,
        scheduled_count=2,
        unsolvable_count=0,
        conflict_count=1,
        objective_value=1000.0,
        summary=(
            "DEMO SNAPSHOT (illustrative only; not generated by CP-SAT): two exams share "
            "the demo faculty member and were initially assigned the same slot. The example "
            "uses an assumed 1000-point H3 clash penalty."
        ),
    )
    after_run = _ensure_run(
        run_id="DEMO-SNAPSHOT-AFTER",
        period=HISTORY_PERIOD_AFTER,
        admin=admin,
        created_at=old_history + dt.timedelta(days=1),
        status=SolverRun.Status.COMPLETED,
        considered_count=2,
        scheduled_count=2,
        unsolvable_count=0,
        conflict_count=0,
        objective_value=24.0,
        summary=(
            "DEMO SNAPSHOT (illustrative only; not generated by CP-SAT): moving one exam "
            "to a separate date removes the 1000-point H3 clash; the illustrative remaining "
            "score of 24 represents other soft costs."
        ),
    )
    capacity_run = _ensure_run(
        run_id="DEMO-SNAPSHOT-CAPACITY",
        period=HISTORY_PERIOD_CAPACITY,
        admin=admin,
        created_at=old_history + dt.timedelta(days=2),
        status=SolverRun.Status.COMPLETED,
        considered_count=1,
        scheduled_count=0,
        unsolvable_count=1,
        conflict_count=1,
        objective_value=None,
        summary=(
            "DEMO SNAPSHOT (illustrative only; not generated by CP-SAT): no active room "
            f"meets the submitted minimum capacity of {capacity_constraint.min_capacity} "
            f"(largest active room: {largest_room_capacity}), so this constraint has no feasible room domain."
        ),
    )

    _ensure_placement(
        course=selected_offerings[0].course,
        room=active_rooms[0],
        time_slot=before_slot,
        constraint=constraint_a,
        run=before_run,
        admin=admin,
        locked=False,
        created_at=old_history,
    )
    _ensure_placement(
        course=selected_offerings[1].course,
        room=active_rooms[1],
        time_slot=before_slot,
        constraint=constraint_b,
        run=before_run,
        admin=admin,
        locked=False,
        created_at=old_history,
    )
    _ensure_placement(
        course=selected_offerings[0].course,
        room=active_rooms[0],
        time_slot=after_slot_a,
        constraint=constraint_a,
        run=after_run,
        admin=admin,
        locked=True,
        created_at=old_history + dt.timedelta(days=1),
    )
    _ensure_placement(
        course=selected_offerings[1].course,
        room=active_rooms[1],
        time_slot=after_slot_b,
        constraint=constraint_b,
        run=after_run,
        admin=admin,
        locked=True,
        created_at=old_history + dt.timedelta(days=1),
    )

    _ensure_conflict(
        run=before_run,
        course_a=selected_offerings[0].course,
        course_b=selected_offerings[1].course,
        reason="Same instructor and time slot",
        suggested_fix=(
            f"Move {selected_offerings[1].course.course_id} to a different date or slot. "
            "The after-snapshot demonstrates that change."
        ),
        resolved=True,
        action="manual",
        created_at=old_history,
    )
    _ensure_conflict(
        run=capacity_run,
        course_a=selected_offerings[2].course,
        course_b=None,
        reason="No active room meets the required capacity",
        suggested_fix=(
            f"Required capacity is {capacity_constraint.min_capacity}; the largest active room "
            f"holds {largest_room_capacity}. Select a larger room or revise the request."
        ),
        resolved=False,
        action="",
        created_at=old_history + dt.timedelta(days=2),
    )

    approved_example = _ensure_demo_request(
        faculty=faculty_user,
        offering=approved_offering,
        scenario="approved example",
        exam_type=ExamRoomRequest.ExamType.MIDTERM,
        start=request_start,
        end=request_end,
        created_at=old_history,
    )
    if approved_example.status != ExamRoomRequest.Status.APPROVED:
        approved_example.offering = approved_offering
        approved_example.window_start = request_start
        approved_example.window_end = request_end
        approved_example.save(update_fields=["offering", "window_start", "window_end"])
        if approved_example.status == ExamRoomRequest.Status.NO_SLOT:
            exam_requests.recheck_request(approved_example)
            approved_example.refresh_from_db()
    if approved_example.status == ExamRoomRequest.Status.SUBMITTED:
        exam_requests.approve_request(approved_example.pk, agent)
        approved_example.refresh_from_db()
    if approved_example.status == ExamRoomRequest.Status.APPROVED:
        ExamRoomRequest.objects.filter(pk=approved_example.pk).update(
            reviewed_at=old_history + dt.timedelta(hours=1)
        )
        approved_example.bookings.update(created_at=old_history + dt.timedelta(hours=1))
    if not approved_example.checker_note.startswith(f"{DEMO_PREFIX} approved example."):
        approved_example.checker_note = (
            f"{DEMO_PREFIX} approved example. {approved_example.checker_note}"
        )
        approved_example.save(update_fields=["checker_note"])

    friday = today + dt.timedelta(days=(4 - today.weekday()) % 7)
    _ensure_demo_request(
        faculty=faculty_user,
        offering=selected_offerings[1],
        scenario="no-slot example (Friday-only window)",
        exam_type=ExamRoomRequest.ExamType.CLASS_TEST,
        start=friday,
        end=friday,
        created_at=old_history + dt.timedelta(days=1),
    )
    returned_example = _ensure_demo_request(
        faculty=faculty_user,
        offering=selected_offerings[1],
        scenario="returned example",
        exam_type=ExamRoomRequest.ExamType.FINAL,
        start=request_start,
        end=request_end,
        created_at=old_history + dt.timedelta(days=2),
    )
    if returned_example.status == ExamRoomRequest.Status.SUBMITTED:
        exam_requests.return_request(
            returned_example,
            agent,
            f"{DEMO_PREFIX} Add the requested proctoring details, then resubmit.",
        )
    if returned_example.status == ExamRoomRequest.Status.RETURNED:
        ExamRoomRequest.objects.filter(pk=returned_example.pk).update(
            reviewed_at=old_history + dt.timedelta(days=2, hours=1)
        )

    pending_example = _ensure_demo_request(
        faculty=faculty_user,
        offering=selected_offerings[2],
        scenario="waiting-for-agent example",
        exam_type=ExamRoomRequest.ExamType.MIDTERM,
        start=request_start,
        end=request_end,
        created_at=old_history + dt.timedelta(days=3),
    )

    return {
        "users": User.objects.filter(username__startswith="demo_").count(),
        "faculty_requests": ExamRoomRequest.objects.filter(
            requested_by=faculty_user, checker_note__startswith=DEMO_PREFIX
        ).count(),
        "solver_runs": SolverRun.objects.filter(run_id__startswith="DEMO-SNAPSHOT-").count(),
        "conflict_reports": ConflictReport.objects.filter(run_id__startswith="DEMO-SNAPSHOT-").count(),
        "published_entries": PublishedSchedule.objects.filter(
            time_slot__exam_period__startswith="DEMO-HISTORY-",
            catalog_course__isnull=False,
        ).count(),
        "request_statuses": {
            "approved_example": approved_example.status,
            "pending_example": pending_example.status,
            "returned_example": returned_example.status,
        },
    }
