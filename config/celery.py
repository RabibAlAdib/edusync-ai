"""
The Celery application instance.

Week 1-3 added `django_celery_beat`/`django_celery_results` to
INSTALLED_APPS but never actually instantiated a Celery app — there was
no task to run yet. Week 4 is the first week with real background work
(the Drive sync pipeline), so this file (and the two lines it adds to
`config/__init__.py`) is the missing piece that makes `@shared_task`
decorated functions in any app (`ingestion.tasks`, and whichever future
app needs one) actually register and run.
"""

import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

app = Celery("edusync")

# Reads every CELERY_* setting from Django settings (CELERY_BROKER_URL,
# CELERY_RESULT_BACKEND, etc. — already defined in config/settings/base.py
# since Week 1's scaffold).
app.config_from_object("django.conf:settings", namespace="CELERY")

# Auto-discovers a `tasks.py` in every app listed in INSTALLED_APPS.
app.autodiscover_tasks()
