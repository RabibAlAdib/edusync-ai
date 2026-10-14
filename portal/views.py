from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import redirect
from django.views import View
from django.views.generic import TemplateView

from accounts.mixins import RoleRequiredMixin

# Sidebar nav per role, keyed off the Appendix "UI Screen -> Django Route"
# table in the Development Implementation Plan. Screens not yet built
# this week link to "#" (chrome only) rather than a route that 404s;
# Dashboard and Settings are the two screens Week 2 actually builds.

ADMIN_NAV = [
    {"key": "dashboard", "label": "Dashboard", "icon": "\U0001F3E0", "url": "/admin-portal/"},
    {"key": "users", "label": "Users & Departments", "icon": "\U0001F465", "url": "/admin/accounts/user/"},
    {"key": "buildings", "label": "Buildings & Rooms", "icon": "\U0001F3E2", "url": "#"},
    {"key": "scheduler_setup", "label": "Scheduler Setup", "icon": "\U0001F9EE", "url": "#"},
    {"key": "conflicts", "label": "Conflict Report", "icon": "⚠️", "url": "#"},
    {"key": "published", "label": "Published Schedule", "icon": "\U0001F4C5", "url": "#"},
    {"key": "settings", "label": "Settings", "icon": "⚙️", "url": "/settings/"},
]

FACULTY_NAV = [
    {"key": "dashboard", "label": "Dashboard", "icon": "\U0001F3E0", "url": "/faculty/"},
    {"key": "courses", "label": "Courses", "icon": "\U0001F4DA", "url": "/faculty/courses/"},
    {
        "key": "sources",
        "label": "Sources: Drive Training",
        "icon": "\U0001F4C1",
        # Drive training is per-course (FR-006) — there's no single
        # cross-course Sources URL, so this points at the course list,
        # which now has a "Sources" link on every row (Week 4).
        "url": "/faculty/courses/",
    },
    {"key": "solution_formats", "label": "Solution-Format Upload", "icon": "\U0001F5BC️", "url": "#"},
    {"key": "evaluations", "label": "Evaluations", "icon": "\U0001F4DD", "url": "#"},
    {"key": "insights", "label": "Insights", "icon": "\U0001F4CA", "url": "#"},
    {"key": "constraints", "label": "Exam & Routine Constraints", "icon": "\U0001F5D3️", "url": "#"},
    {"key": "settings", "label": "Settings", "icon": "⚙️", "url": "/settings/"},
]

STUDENT_NAV = [
    {"key": "dashboard", "label": "Dashboard", "icon": "\U0001F3E0", "url": "/student/"},
    {"key": "courses", "label": "My Courses", "icon": "\U0001F4DA", "url": "/student/courses/"},
    {"key": "chatbot", "label": "AI Chatbot", "icon": "\U0001F4AC", "url": "#"},
    {"key": "progress", "label": "Progress", "icon": "\U0001F4C8", "url": "#"},
    {"key": "schedule", "label": "Schedule", "icon": "\U0001F4C5", "url": "#"},
    {"key": "assignments", "label": "Assignments", "icon": "\U0001F4E4", "url": "#"},
    {"key": "settings", "label": "Settings", "icon": "⚙️", "url": "/settings/"},
]

NAV_BY_ROLE = {"admin": ADMIN_NAV, "faculty": FACULTY_NAV, "student": STUDENT_NAV}


class RootRedirectView(View):
    """"/" sends an authenticated user to their role dashboard, else login."""

    def get(self, request):
        if request.user.is_authenticated:
            return redirect(request.user.get_role_redirect_url())
        return redirect("accounts:login")


class AdminDashboardView(RoleRequiredMixin, TemplateView):
    """Screen #2 Admin Dashboard (Overview) — chrome only this week."""

    allowed_role = "admin"
    template_name = "portal/dashboard_admin.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(page_title="Admin Dashboard", active_nav="dashboard", nav_items=ADMIN_NAV)
        return ctx


class FacultyDashboardView(RoleRequiredMixin, TemplateView):
    """Screen #8 Faculty Dashboard (Overview) — chrome only this week."""

    allowed_role = "faculty"
    template_name = "portal/dashboard_faculty.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(page_title="Faculty Dashboard", active_nav="dashboard", nav_items=FACULTY_NAV)
        return ctx


class StudentDashboardView(RoleRequiredMixin, TemplateView):
    """Screen #15 Student Dashboard (Home) — chrome only this week."""

    allowed_role = "student"
    template_name = "portal/dashboard_student.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(page_title="Student Dashboard", active_nav="dashboard", nav_items=STUDENT_NAV)
        return ctx


class SettingsView(LoginRequiredMixin, TemplateView):
    """
    Screen #21 Shared — Account & Notification Settings. One template,
    parameterized per role, per the Appendix row for this screen.
    """

    template_name = "portal/settings.html"
    login_url = "/accounts/login/"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        nav_items = NAV_BY_ROLE.get(self.request.user.role, [])
        ctx.update(page_title="Settings", active_nav="settings", nav_items=nav_items)
        return ctx
