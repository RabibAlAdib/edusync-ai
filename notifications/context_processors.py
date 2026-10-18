"""
notifications/context_processors.py — makes the unread notification
count (and the 5 most recent notifications, for the bell dropdown)
available to every template without each view having to fetch it.
Registered in config/settings/base.py's TEMPLATES[0]["OPTIONS"]
["context_processors"]. Deliberately cheap: two small indexed queries,
skipped entirely for anonymous requests.
"""

from __future__ import annotations

from .models import Notification


def notifications(request):
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {}
    qs = Notification.objects.filter(recipient=user)
    return {
        "unread_notification_count": qs.filter(read=False).count(),
        "recent_notifications": list(qs[:5]),
    }
