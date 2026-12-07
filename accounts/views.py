from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout as auth_logout
from django.contrib.auth.views import LoginView
from django.db import models
from django.shortcuts import redirect
from django.urls import reverse
from django.views.generic import CreateView, ListView

from .forms import AdminUserCreationForm, DepartmentForm, RoleLoginForm
from .mixins import RoleRequiredMixin
from .models import Department, User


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

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["demo_accounts"] = (
            ("Admin", "rabib303"),
            ("Faculty", "54348"),
            ("Student", "2221005"),
        )
        can_show_password = getattr(settings, "SHOW_DEMO_LOGIN_PASSWORDS", False)
        context["demo_password"] = (
            getattr(settings, "DEMO_LOGIN_PASSWORD", "") if can_show_password else ""
        )
        return context


def logout_view(request):
    auth_logout(request)
    return redirect("accounts:login")


# ---------------------------------------------------------------------
# Admin — Users & Department Management (#70). Lives in accounts, not
# portal, because it's accounts.User/accounts.Department's own screen —
# same cross-app convention already used by chat/views.py and
# evaluation/views.py, which import portal's nav lists regardless of the
# LOCAL_APPS dependency order (accounts sits before portal in that order
# anyway, so this isn't even the exception case, just the normal one).
# ---------------------------------------------------------------------


class AdminUserListView(RoleRequiredMixin, ListView):
    """
    Filterable user table (?role=, ?department=) plus the Departments
    card (department list with user counts + inline Add Department).
    Edit/delete and bulk actions are out of scope this week — Create +
    filter is what #70 asks for; nothing here blocks adding them later.
    """

    allowed_role = "admin"
    template_name = "accounts/admin_user_list.html"
    context_object_name = "users"
    paginate_by = 25

    def get_queryset(self):
        qs = User.objects.select_related("department").order_by("username")
        role = self.request.GET.get("role", "")
        department_id = self.request.GET.get("department", "")
        if role:
            qs = qs.filter(role=role)
        if department_id:
            qs = qs.filter(department_id=department_id)
        return qs

    def get_context_data(self, **kwargs):
        from portal.views import ADMIN_NAV
        from courses.models import CourseDepartment, CourseSchool

        ctx = super().get_context_data(**kwargs)
        departments = Department.objects.annotate(user_count=models.Count("users")).order_by("name")
        catalog_schools = CourseSchool.objects.prefetch_related("departments").all()
        ctx.update(
            page_title="Users & Departments",
            active_nav="users",
            nav_items=ADMIN_NAV,
            role_choices=User.Role.choices,
            departments=departments,
            catalog_schools=catalog_schools,
            catalog_department_count=CourseDepartment.objects.count(),
            department_form=DepartmentForm(),
            selected_role=self.request.GET.get("role", ""),
            selected_department=self.request.GET.get("department", ""),
        )
        return ctx


class AdminUserCreateView(RoleRequiredMixin, CreateView):
    allowed_role = "admin"
    model = User
    form_class = AdminUserCreationForm
    template_name = "accounts/admin_user_form.html"

    def form_valid(self, form):
        messages.success(self.request, f"User {form.instance.username} created.")
        return super().form_valid(form)

    def get_success_url(self):
        return reverse("accounts:admin_user_list")

    def get_context_data(self, **kwargs):
        from portal.views import ADMIN_NAV

        ctx = super().get_context_data(**kwargs)
        ctx.update(page_title="Add User", active_nav="users", nav_items=ADMIN_NAV)
        return ctx


class AdminDepartmentCreateView(RoleRequiredMixin, CreateView):
    """POST-only in practice (the Departments card's inline form) — a GET
    here is only ever a stray/bookmarked request, so it just redirects
    back rather than rendering a lone department form on its own page."""

    allowed_role = "admin"
    model = Department
    form_class = DepartmentForm

    def get(self, request, *args, **kwargs):
        return redirect("accounts:admin_user_list")

    def form_valid(self, form):
        messages.success(self.request, f"Department {form.instance.code} added.")
        return super().form_valid(form)

    def form_invalid(self, form):
        messages.error(
            self.request,
            "Couldn't add that department: " + " ".join(
                f"{field}: {', '.join(errs)}" for field, errs in form.errors.items()
            ),
        )
        return redirect("accounts:admin_user_list")

    def get_success_url(self):
        return reverse("accounts:admin_user_list")
