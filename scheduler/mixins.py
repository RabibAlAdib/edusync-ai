from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.shortcuts import redirect

from .models import SchedulingAgentAssignment


class SchedulingAgentRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    """
    Gate a view to a user who currently holds at least one *active*
    SchedulingAgentAssignment — not a 4th `accounts.User.Role` value (see
    scheduler.models' module docstring). Any Faculty member can see the
    "Scheduling Agent Queue" nav link; only one actually holding an
    assignment can open the queue itself.
    """

    login_url = "/accounts/login/"

    def test_func(self):
        user = self.request.user
        return user.is_authenticated and SchedulingAgentAssignment.objects.filter(
            agent=user, active=True
        ).exists()

    def handle_no_permission(self):
        user = self.request.user
        if user.is_authenticated and user.role == "faculty":
            messages.info(
                self.request,
                "The Scheduling Agent Queue is available only to faculty assigned as a scheduling agent.",
            )
            return redirect("portal:faculty_dashboard")
        return super().handle_no_permission()
