"""
Celery wrappers around services.sync_course_folder.

Two trigger paths per the Proposal's "push notifications plus scheduled
polling as the reliable fallback": `sync_course_folder_task` is called
directly from the Drive webhook receiver (views.DriveWebhookView) when a
push notification arrives, and `sync_all_course_folders` is the polling
fallback, run on a Celery Beat schedule (see migrations/0002 for the
PeriodicTask row this ships with).

The Faculty "Sync Now" button (views.FacultySyncNowView) calls
services.sync_course_folder() directly, not through this module — a
user waiting on a page click wants the result in that same request, not
a background job id to poll. Running it live still needs a worker and
Redis, which (same as Week 1's docker-compose.yml) this sandbox can't
start — see the progress tracker.
"""

from __future__ import annotations

from celery import shared_task

from .services import sync_course_folder


@shared_task(name="ingestion.sync_course_folder_task")
def sync_course_folder_task(course_id: int) -> dict:
    from courses.models import Course

    course = Course.objects.get(pk=course_id)
    result = sync_course_folder(course)
    return {
        "new": result.new,
        "changed": result.changed,
        "retried": result.retried,
        "unchanged": result.unchanged,
        "failed": result.failed,
        "error": result.error,
    }


@shared_task(name="ingestion.sync_all_course_folders")
def sync_all_course_folders() -> list[dict]:
    """The Celery Beat polling fallback — resyncs every course with a Drive link set."""
    from courses.models import Course

    course_ids = list(Course.objects.exclude(drive_folder_link="").values_list("pk", flat=True))
    return [sync_course_folder_task(course_id) for course_id in course_ids]
