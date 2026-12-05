"""
notifications/receivers.py — the listening half of scheduler.signals'
`schedule_published`/`constraint_returned` and evaluation.signals'
`evaluation_reviewed`. `notifications` is allowed to import `scheduler`
and `evaluation` (it comes after both in LOCAL_APPS' dependency order);
neither of them imports this module back. Connected in
NotificationsConfig.ready() — see notifications/apps.py.
"""

from __future__ import annotations

from django.dispatch import receiver

from evaluation.signals import evaluation_reviewed
from scheduler.signals import constraint_returned, exam_request_decided, schedule_published

from .models import Notification


@receiver(schedule_published)
def _notify_schedule_published(sender, *, course, time_slot, constraint=None, **kwargs):
    from courses.models import Enrollment

    # Not the Admin-only /scheduler-admin/published-schedule/ — the
    # recipients here are a Faculty course owner and enrolled Students,
    # neither of whom can reach that screen. scheduler:my_schedule is the
    # read-only, role-scoped equivalent built in this same Week 10 pass
    # specifically so this link actually resolves for its recipients.
    link = "/schedule/"
    course_code = getattr(course, "code", None) or course.course_id
    message = f"The exam schedule for {course_code} has been published: {time_slot.date} {time_slot.start_time}."
    if hasattr(course, "owner_id"):
        recipients = {course.owner_id}
        recipients.update(Enrollment.objects.filter(course=course).values_list("student_id", flat=True))
    else:
        from university_data.models import UniversityStudentEnrollment

        recipients = set(
            course.assigned_faculty.values_list("user_id", flat=True)
        )
        recipients.update(
            UniversityStudentEnrollment.objects.filter(course=course).values_list(
                "student__user_id", flat=True
            )
        )
    Notification.objects.bulk_create(
        [
            Notification(
                recipient_id=recipient_id,
                category=Notification.Category.SCHEDULE_PUBLISHED,
                message=message,
                link=link,
            )
            for recipient_id in recipients
        ]
    )


@receiver(constraint_returned)
def _notify_constraint_returned(sender, *, constraint, **kwargs):
    Notification.objects.create(
        recipient=constraint.submitted_by,
        category=Notification.Category.CONSTRAINT_RETURNED,
        message=f"Your exam constraint for {constraint.course_code} was returned: {constraint.agent_note}",
        link="/faculty/constraints/",
    )


@receiver(evaluation_reviewed)
def _notify_evaluation_reviewed(sender, *, evaluation, **kwargs):
    verdict = "approved" if evaluation.status == evaluation.Status.APPROVED else "revised"
    Notification.objects.create(
        recipient=evaluation.student,
        category=Notification.Category.EVALUATION_REVIEWED,
        message=(
            f"Your {evaluation.course.code} submission was reviewed ({verdict}) — "
            f"score: {evaluation.final_score}."
        ),
        link="/student/assignments/",
    )


@receiver(exam_request_decided)
def _notify_exam_request_decided(sender, *, exam_request, approved, **kwargs):
    """Tell the faculty member, and (when booked) every enrolled student."""
    from university_data.models import UniversityStudentEnrollment

    course = exam_request.course_id
    if not approved:
        Notification.objects.create(
            recipient=exam_request.requested_by,
            category=Notification.Category.EXAM_ROOM,
            message=f"Your exam room request for {course} was returned: {exam_request.agent_note}",
            link="/faculty/exam-requests/",
        )
        return
    rooms = ", ".join(b.room_id for b in exam_request.bookings.all())
    text = f"{course} exam: {exam_request.slot_text}, room {rooms}."
    recipients = {exam_request.requested_by_id}
    enrolled = UniversityStudentEnrollment.objects.filter(offered_course_id=exam_request.offering_id)
    if exam_request.section_nos:
        enrolled = enrolled.filter(section_no__in=exam_request.section_nos)
    recipients.update(enrolled.values_list("student__user_id", flat=True))
    Notification.objects.bulk_create(
        [
            Notification(
                recipient_id=user_id,
                category=Notification.Category.EXAM_ROOM,
                message=text,
                link="/schedule/",
            )
            for user_id in recipients
            if user_id
        ]
    )
