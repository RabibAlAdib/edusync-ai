"""
notifications/views.py — one screen: every notification for the signed-in
user, newest first. Visiting it marks everything currently shown as read
(so the bell's unread badge clears the moment the user actually looks),
mirroring how most inboxes behave. Open to any authenticated role —
notifications/receivers.py creates rows for admins, faculty and students
alike, so this view is role-agnostic rather than gated by RoleRequiredMixin.
"""

from __future__ import annotations

from django.contrib.auth.mixins import LoginRequiredMixin
from django.views.generic import ListView

from portal.views import NAV_BY_ROLE, faculty_nav_for

from .models import Notification


class NotificationListView(LoginRequiredMixin, ListView):
    model = Notification
    template_name = "notifications/list.html"
    context_object_name = "notifications"
    paginate_by = 25

    def get_queryset(self):
        return Notification.objects.filter(recipient=self.request.user)

    def get(self, request, *args, **kwargs):
        response = super().get(request, *args, **kwargs)
        # Mark as read only the page actually rendered, not every
        # notification the user has ever received.
        shown_ids = [n.pk for n in self.object_list]
        if shown_ids:
            Notification.objects.filter(pk__in=shown_ids, read=False).update(read=True)
        return response

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        nav_items = (
            faculty_nav_for(self.request.user)
            if self.request.user.role == "faculty"
            else NAV_BY_ROLE.get(self.request.user.role, [])
        )
        ctx.update(
            page_title="Notifications",
            active_nav="notifications",
            nav_items=nav_items,
        )
        return ctx
