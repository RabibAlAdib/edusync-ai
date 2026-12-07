from __future__ import annotations

import datetime as dt

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from accounts.models import AuditLog
from chat.intents import Intent
from chat.models import (
    Conversation,
    FacultyMessageEntry,
    FacultyMessageThread,
    Message,
)
from courses.models import Course, Enrollment
from demo_data.seed_exam_history import DemoDataError, DEMO_PREFIX
from evaluation.models import Evaluation
from notifications.models import Notification
from scheduler import exam_requests
from scheduler.exam_models import ExamRoomRequest
from scheduler.models import PublishedSchedule, Room, TimeSlot
from university_data.models import (
    FacultyCourseAssignment,
    StudentCompletedCourse,
    UniversityFaculty,
    UniversityOffering,
    UniversityProgram,
    UniversityProgramPlanEntry,
    UniversityStudent,
)


ADMIN_USERNAME = "rabib303"
FACULTY_USERNAME = "54348"
STUDENT_USERNAME = "2221005"
TRIAL_COURSE_CODE = "TRIAL2221005"
TRIAL_SCHEDULE_PERIOD = "DEMO-HISTORY-DEFAULT-ACCOUNTS"


def _required_user(username: str, role: str):
    user = get_user_model().objects.filter(username=username, role=role).first()
    if user is None:
        raise DemoDataError(
            f"Required {role} account {username!r} was not found; create the test accounts before loading trial data."
        )
    return user


def _ensure_exchange(*, conversation, question, answer, intent, needs_attention=False):
    student_message, _ = Message.objects.get_or_create(
        conversation=conversation,
        sender=Message.Sender.STUDENT,
        content=question,
        defaults={"intent": intent},
    )
    if student_message.intent != intent:
        student_message.intent = intent
        student_message.save(update_fields=["intent"])

    assistant_message, _ = Message.objects.get_or_create(
        replies_to=student_message,
        defaults={
            "conversation": conversation,
            "sender": Message.Sender.ASSISTANT,
            "content": answer,
            "is_complete": True,
            "needs_faculty_attention": needs_attention,
        },
    )
    changed_fields = []
    for field, value in (
        ("content", answer),
        ("is_complete", True),
        ("needs_faculty_attention", needs_attention),
    ):
        if getattr(assistant_message, field) != value:
            setattr(assistant_message, field, value)
            changed_fields.append(field)
    if changed_fields:
        assistant_message.save(update_fields=changed_fields)
    return student_message, assistant_message


def _ensure_notification(*, recipient, category, message, link):
    Notification.objects.get_or_create(
        recipient=recipient,
        category=category,
        message=message,
        defaults={"link": link},
    )


def _ensure_trial_exam_request(faculty, faculty_profile):
    marker = f"{DEMO_PREFIX} Default-account trial request."
    request = ExamRoomRequest.objects.filter(
        requested_by=faculty,
        checker_note__startswith=marker,
    ).first()
    if request is not None:
        return request

    assigned_course_ids = FacultyCourseAssignment.objects.filter(
        faculty=faculty_profile
    ).values_list("course_id", flat=True)
    offerings = list(
        UniversityOffering.objects.filter(
            course_id__in=assigned_course_ids,
            sections__isnull=False,
        )
        .select_related("course")
        .order_by("-year", "-semester_no", "offered_course_id")
        .distinct()
    )
    if not offerings:
        raise DemoDataError(
            f"Faculty account {FACULTY_USERNAME!r} has no assigned course offerings with sections."
        )

    today = timezone.localdate()
    window_start = today + dt.timedelta(days=1)
    window_end = today + dt.timedelta(days=14)
    selected_offering = offerings[0]
    for offering in offerings:
        result, _ = exam_requests.run_checker(
            offering, [], window_start, window_end
        )
        if result.options:
            selected_offering = offering
            break

    request = exam_requests.submit_request(
        faculty,
        selected_offering,
        [],
        ExamRoomRequest.ExamType.MIDTERM,
        window_start,
        window_end,
    )
    request.checker_note = f"{marker} {request.checker_note}"
    request.save(update_fields=["checker_note"])
    ExamRoomRequest.objects.filter(pk=request.pk).update(
        created_at=timezone.now() - dt.timedelta(days=3)
    )
    return request


@transaction.atomic
def load_default_account_trial_data():
    """Create labeled, repeatable trial records for the three existing test accounts."""
    admin = _required_user(ADMIN_USERNAME, "admin")
    faculty = _required_user(FACULTY_USERNAME, "faculty")
    student = _required_user(STUDENT_USERNAME, "student")

    faculty_profile = (
        UniversityFaculty.objects.select_related("department", "school")
        .filter(user=faculty)
        .first()
    )
    if faculty_profile is None or faculty_profile.department_id is None:
        raise DemoDataError(
            f"Faculty account {FACULTY_USERNAME!r} needs an imported department profile."
        )

    department = faculty_profile.department
    program = UniversityProgram.objects.filter(
        department=department, program_code=department.code
    ).first()
    if program is None:
        program = UniversityProgram.objects.filter(department=department).first()
    if program is None:
        raise DemoDataError(
            f"No university program exists for faculty department {department.code!r}."
        )

    plan_entries = list(
        UniversityProgramPlanEntry.objects.filter(
            program=program,
            semester_no__lte=2,
            course__isnull=False,
        )
        .select_related("course")
        .order_by("semester_no", "source_row_number")
    )
    if not plan_entries:
        plan_entries = list(
            UniversityProgramPlanEntry.objects.filter(
                program=program, course__isnull=False
            )
            .select_related("course")
            .order_by("semester_no", "source_row_number")
        )
    catalog_courses = []
    seen_course_ids = set()
    for entry in plan_entries:
        if entry.course_id not in seen_course_ids:
            catalog_courses.append(entry.course)
            seen_course_ids.add(entry.course_id)
        if len(catalog_courses) == 5:
            break
    if not catalog_courses:
        raise DemoDataError(
            f"University program {program.program_code!r} has no catalog courses for a trial transcript."
        )

    existing_profile = UniversityStudent.objects.filter(user=student).first()
    if existing_profile and existing_profile.student_id != STUDENT_USERNAME:
        raise DemoDataError(
            f"Student account {STUDENT_USERNAME!r} is already linked to a different student ID."
        )
    if existing_profile and not existing_profile.name.startswith(DEMO_PREFIX):
        raise DemoDataError(
            f"Student account {STUDENT_USERNAME!r} already has a non-demo imported profile; refusing to replace it."
        )
    profile, created = UniversityStudent.objects.get_or_create(
        student_id=STUDENT_USERNAME,
        defaults={
            "user": student,
            "name": f"{DEMO_PREFIX} Student Trial Account",
            "department": department,
            "school": faculty_profile.school,
            "completed_credit": sum(course.credit for course in catalog_courses),
            "joining_date": timezone.localdate() - dt.timedelta(days=365),
            "advisor_faculty": faculty_profile,
            "semester_count": 3,
            "year": 2,
            "program": program,
            "current_term": f"{DEMO_PREFIX} Trial Term",
            "current_credit": 0,
            "admission_term": f"{DEMO_PREFIX} Trial Admission",
        },
    )
    if profile.user_id != student.pk:
        raise DemoDataError(
            f"Student ID {STUDENT_USERNAME!r} is already linked to a different account."
        )
    if not created and not profile.name.startswith(DEMO_PREFIX):
        raise DemoDataError(
            f"Student ID {STUDENT_USERNAME!r} belongs to a non-demo profile; refusing to overwrite it."
        )

    profile.name = f"{DEMO_PREFIX} Student Trial Account"
    profile.department = department
    profile.school = faculty_profile.school
    profile.completed_credit = sum(course.credit for course in catalog_courses)
    profile.advisor_faculty = faculty_profile
    profile.semester_count = 3
    profile.year = 2
    profile.program = program
    profile.current_term = f"{DEMO_PREFIX} Trial Term"
    profile.current_credit = 0
    profile.admission_term = f"{DEMO_PREFIX} Trial Admission"
    profile.save()

    next_position = (
        StudentCompletedCourse.objects.filter(student=profile).aggregate(
            maximum=Max("position")
        )["maximum"]
        or 0
    ) + 1
    for catalog_course in catalog_courses:
        _, created_link = StudentCompletedCourse.objects.get_or_create(
            student=profile,
            course=catalog_course,
            defaults={"position": next_position},
        )
        if created_link:
            next_position += 1

    trial_course, created = Course.objects.get_or_create(
        department=faculty.department,
        code=TRIAL_COURSE_CODE,
        defaults={
            "owner": faculty,
            "title": f"{DEMO_PREFIX} Student Trial Course",
            "description": (
                "A seeded course for exercising student enrollment, AI chat, "
                "faculty review, messaging, and schedule screens."
            ),
            "is_student_visible": True,
        },
    )
    if not created and (
        trial_course.owner_id != faculty.pk
        or not trial_course.title.startswith(DEMO_PREFIX)
    ):
        raise DemoDataError(
            f"Course code {TRIAL_COURSE_CODE!r} is already used by a non-demo course."
        )
    trial_course.title = f"{DEMO_PREFIX} Student Trial Course"
    trial_course.description = (
        "A seeded course for exercising student enrollment, AI chat, "
        "faculty review, messaging, and schedule screens."
    )
    trial_course.is_student_visible = True
    trial_course.save()
    Enrollment.objects.get_or_create(student=student, course=trial_course)

    room = Room.objects.filter(status=Room.Status.ACTIVE).first()
    if room is None:
        raise DemoDataError("No active scheduler room exists for the trial schedule.")
    time_slot, _ = TimeSlot.objects.get_or_create(
        exam_period=TRIAL_SCHEDULE_PERIOD,
        slot_index=1,
        defaults={
            "date": timezone.localdate() + dt.timedelta(days=3),
            "start_time": dt.time(10, 0),
            "end_time": dt.time(11, 30),
        },
    )
    published_schedule, _ = PublishedSchedule.objects.get_or_create(
        course=trial_course,
        time_slot=time_slot,
        defaults={
            "room": room,
            "is_locked": True,
            "published_by": admin,
            "published_at": timezone.now(),
        },
    )
    if not published_schedule.is_locked:
        published_schedule.is_locked = True
        published_schedule.published_by = admin
        published_schedule.published_at = timezone.now()
        published_schedule.save(
            update_fields=["is_locked", "published_by", "published_at"]
        )

    conversation, _ = Conversation.objects.get_or_create(
        student=student, course=trial_course
    )
    _ensure_exchange(
        conversation=conversation,
        question=(
            f"{DEMO_PREFIX} Can you show me how to ask a course-content question?"
        ),
        answer=(
            f"{DEMO_PREFIX} This completed assistant reply is sample data. "
            "Connect approved course materials and an AI provider for live answers."
        ),
        intent=Intent.RAG,
    )
    _ensure_exchange(
        conversation=conversation,
        question=f"{DEMO_PREFIX} Where can I see my trial schedule?",
        answer=(
            f"{DEMO_PREFIX} This sample exchange demonstrates schedule-related "
            "chat history; use My Schedule to see the seeded entry."
        ),
        intent=Intent.STRUCTURED_DATA,
    )
    escalation_question, _ = _ensure_exchange(
        conversation=conversation,
        question=f"{DEMO_PREFIX} Please ask my faculty member to review this topic.",
        answer=(
            f"{DEMO_PREFIX} Sample escalation recorded for faculty follow-up."
        ),
        intent=Intent.ESCALATION,
        needs_attention=True,
    )
    homework_question, _ = _ensure_exchange(
        conversation=conversation,
        question=(
            f"{DEMO_PREFIX} Please review this practice answer. "
            "This sample has no uploaded attachment."
        ),
        answer=(
            f"{DEMO_PREFIX} This evaluation is seeded practice data; "
            "no AI grading or real submission was performed."
        ),
        intent=Intent.HOMEWORK_EVAL,
    )

    Evaluation.objects.get_or_create(
        message=homework_question,
        defaults={
            "course": trial_course,
            "student": student,
            "max_score": 100,
            "ai_suggested_score": 76,
            "ai_feedback": (
                f"{DEMO_PREFIX} Sample pending review. No AI grading was run."
            ),
            "status": Evaluation.Status.PENDING,
        },
    )
    reviewed_question, _ = _ensure_exchange(
        conversation=conversation,
        question=(
            f"{DEMO_PREFIX} Show me an example of a faculty-reviewed practice result."
        ),
        answer=(
            f"{DEMO_PREFIX} This completed sample links to a reviewed practice evaluation."
        ),
        intent=Intent.HOMEWORK_EVAL,
    )
    reviewed_evaluation, _ = Evaluation.objects.get_or_create(
        message=reviewed_question,
        defaults={
            "course": trial_course,
            "student": student,
            "max_score": 100,
            "ai_suggested_score": 80,
            "ai_feedback": (
                f"{DEMO_PREFIX} Illustrative estimate only; no AI grading was run."
            ),
            "final_score": 84,
            "faculty_feedback": (
                f"{DEMO_PREFIX} Sample faculty review. This is not a real grade."
            ),
            "status": Evaluation.Status.OVERRIDDEN,
            "reviewed_by": faculty,
            "reviewed_at": timezone.now() - dt.timedelta(days=2),
        },
    )

    thread, _ = FacultyMessageThread.objects.get_or_create(
        student=student,
        faculty=faculty,
        subject=f"{DEMO_PREFIX} Trial student support",
    )
    student_message_text = (
        f"{DEMO_PREFIX} I am testing student-to-faculty messaging."
    )
    FacultyMessageEntry.objects.get_or_create(
        thread=thread,
        sender=student,
        content=student_message_text,
    )
    faculty_message_text = (
        f"{DEMO_PREFIX} Your trial message is visible in the faculty inbox."
    )
    FacultyMessageEntry.objects.get_or_create(
        thread=thread,
        sender=faculty,
        content=faculty_message_text,
    )

    exam_request = _ensure_trial_exam_request(faculty, faculty_profile)
    _ensure_notification(
        recipient=student,
        category=Notification.Category.FACULTY_REPLY,
        message=f"{DEMO_PREFIX} Faculty replied to your trial support message.",
        link=f"/student/messages/{thread.pk}/",
    )
    _ensure_notification(
        recipient=student,
        category=Notification.Category.EVALUATION_REVIEWED,
        message=f"{DEMO_PREFIX} A sample practice evaluation has a faculty review.",
        link="/student/assignments/",
    )
    _ensure_notification(
        recipient=faculty,
        category=Notification.Category.STUDENT_MESSAGE,
        message=f"{DEMO_PREFIX} Student {STUDENT_USERNAME} sent a trial support message.",
        link="/faculty/messages/",
    )
    _ensure_notification(
        recipient=faculty,
        category=Notification.Category.EXAM_ROOM,
        message=(
            f"{DEMO_PREFIX} Trial exam request for {exam_request.course_id}: "
            f"{exam_request.get_status_display()}."
        ),
        link="/faculty/exam-requests/",
    )
    _ensure_notification(
        recipient=admin,
        category=Notification.Category.SCHEDULE_PUBLISHED,
        message=(
            f"{DEMO_PREFIX} Default-account trial records and a sample schedule are available."
        ),
        link="/scheduler-admin/published-schedule/",
    )

    for account in (admin, faculty, student):
        AuditLog.objects.get_or_create(
            actor=admin,
            action="demo_trial_data_loaded",
            target_type="DefaultTrialAccount",
            target_id=account.username,
            defaults={
                "detail": {
                    "marker": DEMO_PREFIX,
                    "username": account.username,
                    "role": account.role,
                }
            },
        )
    AuditLog.objects.get_or_create(
        actor=student,
        action="demo_chat_escalation",
        target_type="ChatMessage",
        target_id=str(escalation_question.pk),
        defaults={
            "detail": {
                "marker": DEMO_PREFIX,
                "conversation_id": conversation.pk,
                "sample": True,
            }
        },
    )
    AuditLog.objects.get_or_create(
        actor=faculty,
        action="demo_trial_evaluation_reviewed",
        target_type="Evaluation",
        target_id=str(reviewed_evaluation.pk),
        defaults={
            "detail": {
                "marker": DEMO_PREFIX,
                "student_username": student.username,
                "sample": True,
            }
        },
    )
    AuditLog.objects.get_or_create(
        actor=faculty,
        action="demo_trial_exam_request",
        target_type="ExamRoomRequest",
        target_id=str(exam_request.pk),
        defaults={
            "detail": {
                "marker": DEMO_PREFIX,
                "course_id": exam_request.course_id,
                "status": exam_request.status,
            }
        },
    )
    AuditLog.objects.get_or_create(
        actor=admin,
        action="demo_trial_schedule_published",
        target_type="PublishedSchedule",
        target_id=str(published_schedule.pk),
        defaults={
            "detail": {
                "marker": DEMO_PREFIX,
                "course_code": trial_course.code,
                "student_username": student.username,
                "sample": True,
            }
        },
    )

    exam_request_marker = f"{DEMO_PREFIX} Default-account trial request."
    return {
        "default_accounts": [ADMIN_USERNAME, FACULTY_USERNAME, STUDENT_USERNAME],
        "student_profiles": UniversityStudent.objects.filter(user=student).count(),
        "completed_course_records": StudentCompletedCourse.objects.filter(
            student=profile
        ).count(),
        "local_trial_enrollments": Enrollment.objects.filter(
            student=student, course=trial_course
        ).count(),
        "trial_chat_messages": Message.objects.filter(
            conversation=conversation, content__startswith=DEMO_PREFIX
        ).count(),
        "trial_evaluations": Evaluation.objects.filter(
            student=student, course=trial_course
        ).count(),
        "faculty_message_entries": FacultyMessageEntry.objects.filter(
            thread=thread
        ).count(),
        "faculty_exam_requests": ExamRoomRequest.objects.filter(
            requested_by=faculty, checker_note__startswith=exam_request_marker
        ).count(),
        "published_trial_schedules": PublishedSchedule.objects.filter(
            course=trial_course, time_slot__exam_period=TRIAL_SCHEDULE_PERIOD
        ).count(),
        "admin_audit_records": AuditLog.objects.filter(
            action="demo_trial_data_loaded", target_type="DefaultTrialAccount"
        ).count(),
        "sample_exam_request_status": exam_request.status,
    }
