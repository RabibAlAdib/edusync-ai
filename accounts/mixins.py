from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin


class RoleRequiredMixin(LoginRequiredMixin, UserPassesTestMixin):
    """
    Gate a view to one role (FR-002: every permission check in the system
    is built on accounts.User.role). Used by every role-specific dashboard
    in portal and, later, by every role-gated view in other apps — defined
    once here rather than re-implemented per app.

    Usage:
        class AdminDashboardView(RoleRequiredMixin, TemplateView):
            allowed_role = "admin"
    """

    allowed_role: str = ""
    login_url = "/accounts/login/"

    def test_func(self):
        user = self.request.user
        return user.is_authenticated and user.role == self.allowed_role
