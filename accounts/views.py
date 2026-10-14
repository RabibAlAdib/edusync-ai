from django.contrib.auth import logout as auth_logout
from django.contrib.auth.views import LoginView
from django.shortcuts import redirect

from .forms import RoleLoginForm


class RoleLoginView(LoginView):
    """
    Screen #1 Login — the pill-shaped card with the Admin/Faculty/Student
    role toggle. Session auth + CSRF per the locked stack decision
    (no JWT); role-based redirect happens in get_success_url().
    """

    template_name = "accounts/login.html"
    authentication_form = RoleLoginForm
    redirect_authenticated_user = True

    def get_success_url(self):
        return self.request.user.get_role_redirect_url()


def logout_view(request):
    auth_logout(request)
    return redirect("accounts:login")
