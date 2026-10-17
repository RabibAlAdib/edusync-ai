from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin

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
