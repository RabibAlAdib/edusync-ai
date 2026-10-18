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
from scheduler.signals import constraint_returned, schedule_published

from .models import Notification


@receiver(schedule_published)
def _notify_schedule_published(sender, *, course, time_slot, **kwargs):
    from courses.models import Enrollment

    # Not the Admin-only /scheduler-admin/published-schedule/ — the
    # recipients here are a Faculty course owner and enrolled Students,
    # neither of whom can reach that screen. scheduler:my_schedule is the
    # read-only, role-scoped equivalent built in this same Week 10 pass
    # specifically so this link actually resolves for its recipients.
    link = "/schedule/"
    message = (
        f"The exam schedule for {course.code} has been published: "
        f"{time_slot.date} {time_slot.start_time}."
    )
    recipients = {course.owner_id}
    recipients.update(
        Enrollment.objects.filter(course=course).values_list("student_id", flat=True)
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
        message=f"Your exam constraint for {constraint.course.code} was returned: {constraint.agent_note}",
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
