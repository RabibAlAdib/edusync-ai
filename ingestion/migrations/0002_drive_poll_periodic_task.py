"""
Registers the Celery Beat polling fallback as a PeriodicTask row, so it
runs the moment a worker+beat process is started against this database —
no manual admin-panel step needed. This is the "scheduled polling as the
reliable fallback" half of the Proposal's Drive integration note; the
"push notifications" half is ingestion.views.DriveWebhookView.

Only observable with a running Celery worker + beat (Redis), which a
deployment must run separately from the Vercel web function.
"""

from django.db import migrations

TASK_NAME = "ingestion.sync_all_course_folders"
PERIODIC_TASK_NAME = "Drive folder poll (every 30 min)"


def create_periodic_task(apps, schema_editor):
    IntervalSchedule = apps.get_model("django_celery_beat", "IntervalSchedule")
    PeriodicTask = apps.get_model("django_celery_beat", "PeriodicTask")

    schedule, _ = IntervalSchedule.objects.get_or_create(every=30, period="minutes")
    PeriodicTask.objects.get_or_create(
        name=PERIODIC_TASK_NAME,
        defaults={"task": TASK_NAME, "interval": schedule, "enabled": True},
    )


def remove_periodic_task(apps, schema_editor):
    PeriodicTask = apps.get_model("django_celery_beat", "PeriodicTask")
    PeriodicTask.objects.filter(name=PERIODIC_TASK_NAME).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("ingestion", "0001_initial"),
        ("django_celery_beat", "0019_alter_periodictasks_options"),
    ]

    operations = [
        migrations.RunPython(create_periodic_task, remove_periodic_task),
    ]
