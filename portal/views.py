import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import DatabaseError, connection
from django.db.models import Count, Q
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import TemplateView

from accounts.mixins import RoleRequiredMixin
from accounts.models import AuditLog
from courses.models import CourseCatalogEntry, CourseSchool
from university_data.models import (
    UniversityAcademicCalendarEvent,
    UniversityClassSession,
    UniversityDatasetNote,
    UniversityDepartment,
    UniversityFaculty,
    UniversityOffering,
    UniversityProgram,
    UniversityProgramPlanEntry,
    UniversityRoom,
    UniversityScheduleTiming,
    UniversitySection,
    UniversityStudent,
    UniversityStudentEnrollment,
    UniversityElectivePoolEntry,
)

from .models import AppSecret
from .secrets import SECRETS_ALLOWLIST, SecretsEncryptionNotConfiguredError, set_secret

logger = logging.getLogger(__name__)

# Sidebar nav per role, keyed off the Appendix "UI Screen -> Django Route"
# table in the Development Implementation Plan. Screens not yet built
# this week link to "#" (chrome only) rather than a route that 404s;
# Dashboard and Settings are the two screens Week 2 actually builds.

ADMIN_NAV = [
    {"key": "dashboard", "label": "Dashboard", "icon": "\U0001F3E0", "url": "/admin-portal/"},
    {"key": "users", "label": "Users & Departments", "icon": "\U0001F465", "url": "/accounts/admin/users/"},
    {"key": "catalog", "label": "University Course Catalog", "icon": "\U0001F4DA", "url": "/catalog/"},
    {"key": "university_data", "label": "Manage University Data", "icon": "\U0001F5C3", "url": "/admin/university_data/"},
    {
        "key": "buildings",
        "label": "Buildings & Rooms",
        "icon": "\U0001F3E2",
        "url": "/scheduler-admin/buildings/",
    },
    {
        "key": "scheduler_setup",
        "label": "Scheduler Setup",
        "icon": "\U0001F9EE",
        "url": "/scheduler-admin/scheduler-setup/",
    },
    {
        "key": "conflicts",
        "label": "Conflict Report",
        "icon": "⚠️",
        "url": "/scheduler-admin/conflicts/",
    },
    {
        "key": "free_slots",
        "label": "Free Slots & Rooms",
        "icon": "\U0001F50E",
        "url": "/scheduler-admin/free-slots/",
    },
    {
        "key": "timetable_check",
        "label": "Timetable & Exam Check",
        "icon": "\u2705",
        "url": "/scheduler-admin/timetable-check/",
    },
    {
        "key": "exam_review",
        "label": "Exam Room Requests",
        "icon": "\U0001F4DD",
        "url": "/agent/exam-requests/",
    },
    {
        "key": "published",
        "label": "Published Schedule",
        "icon": "\U0001F4C5",
        "url": "/scheduler-admin/published-schedule/",
    },
    {"key": "secrets", "label": "Secrets", "icon": "\U0001F510", "url": "/admin-portal/secrets/"},
    {"key": "settings", "label": "Settings", "icon": "⚙️", "url": "/settings/"},
]

FACULTY_NAV = [
    {"key": "dashboard", "label": "Dashboard", "icon": "\U0001F3E0", "url": "/faculty/"},
    {"key": "courses", "label": "Courses", "icon": "\U0001F4DA", "url": "/faculty/courses/"},
    {"key": "catalog", "label": "University Course Catalog", "icon": "\U0001F4DA", "url": "/catalog/"},
    {
        "key": "sources",
        "label": "Sources: Drive Training",
        "icon": "\U0001F4C1",
        # Drive training is per-course (FR-006) — there's no single
        # cross-course Sources URL, so this points at the course list,
        # which now has a "Sources" link on every row (Week 4).
        "url": "/faculty/courses/",
    },
    {
        "key": "solution_formats",
        "label": "Solution-Format Upload",
        "icon": "\U0001F5BC️",
        # Per-course, like Sources above — points at the course list, which
        # now has a "Solution Formats" link on every row (Week 6).
        "url": "/faculty/courses/",
    },
    {
        "key": "evaluations",
        "label": "Evaluations",
        "icon": "\U0001F4DD",
        "url": "/faculty/evaluations/",
    },
    {"key": "insights", "label": "Insights", "icon": "\U0001F4CA", "url": "/faculty/chat/review/"},
    {
        "key": "constraints",
        "label": "Exam & Routine Constraints",
        "icon": "\U0001F5D3️",
        "url": "/faculty/constraints/",
    },
    {
        "key": "agent_queue",
        "label": "Scheduling Agent Queue",
        "icon": "\U0001F9EE",
        # Visible to every Faculty user; SchedulingAgentRequiredMixin (not
        # this nav list) is what actually gates the screen to one currently
        # holding an active SchedulingAgentAssignment — see that mixin's
        # own docstring.
        "url": "/agent/queue/",
    },
    {
        "key": "exam_requests",
        "label": "Exam Room Requests",
        "icon": "\U0001F3EB",
        "url": "/faculty/exam-requests/",
    },
    {"key": "room_requests", "label": "Room Requests", "icon": "\U0001F3EB", "url": "/faculty/room-requests/"},
    {"key": "messages", "label": "Student Messages", "icon": "\U0001F4E8", "url": "/faculty/messages/"},
    {"key": "schedule", "label": "My Schedule", "icon": "\U0001F4C5", "url": "/schedule/"},
    {"key": "settings", "label": "Settings", "icon": "⚙️", "url": "/settings/"},
]

STUDENT_NAV = [
    {"key": "dashboard", "label": "Dashboard", "icon": "\U0001F3E0", "url": "/student/"},
    {"key": "courses", "label": "My Courses", "icon": "\U0001F4DA", "url": "/student/courses/"},
    {"key": "messages", "label": "Contact Faculty", "icon": "\U0001F4E8", "url": "/student/messages/"},
    {"key": "catalog", "label": "University Course Catalog", "icon": "\U0001F4DA", "url": "/catalog/"},
    {"key": "chatbot", "label": "AI Chatbot", "icon": "\U0001F4AC", "url": "/student/chat/"},
    {"key": "progress", "label": "Progress", "icon": "\U0001F4C8", "url": "#"},
    {"key": "schedule", "label": "Schedule", "icon": "\U0001F4C5", "url": "/schedule/"},
    {
        "key": "assignments",
        "label": "Assignments",
        "icon": "\U0001F4E4",
        "url": "/student/assignments/",
    },
    {"key": "settings", "label": "Settings", "icon": "⚙️", "url": "/settings/"},
]

NAV_BY_ROLE = {"admin": ADMIN_NAV, "faculty": FACULTY_NAV, "student": STUDENT_NAV}


def faculty_nav_for(user):
    """Only show the agent queue to Faculty members who are assigned to review it."""
    nav = list(FACULTY_NAV)
    from scheduler.models import SchedulingAgentAssignment

    if not SchedulingAgentAssignment.objects.filter(agent=user, active=True).exists():
        nav = [item for item in nav if item["key"] != "agent_queue"]
    else:
        nav.append(
            {
                "key": "agent_exam",
                "label": "Exam Request Review",
                "icon": "\U0001F4DD",
                "url": "/agent/exam-requests/",
            }
        )
    return nav


def _admin_database_counts():
    user_model = get_user_model()
    counts = user_model.objects.aggregate(
        total_users=Count("pk"),
        admin_accounts=Count("pk", filter=Q(role=user_model.Role.ADMIN)),
        faculty_accounts=Count("pk", filter=Q(role=user_model.Role.FACULTY)),
        student_accounts=Count("pk", filter=Q(role=user_model.Role.STUDENT)),
    )
    counts["student_profiles"] = UniversityStudent.objects.count()
    counts["faculty_profiles"] = UniversityFaculty.objects.count()
    return counts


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
        account_counts = _admin_database_counts()
        dataset_models = (
            ("Course Info", CourseCatalogEntry),
            ("Faculty Info", UniversityFaculty),
            ("Room Info", UniversityRoom),
            ("Schedule Timing", UniversityScheduleTiming),
            ("Enrollment Info", UniversitySection),
            ("Student Info", UniversityStudent),
            ("Department Info", UniversityDepartment),
            ("Program Info", UniversityProgram),
            ("Offered Course Info", UniversityOffering),
            ("Student Enrollment", UniversityStudentEnrollment),
            ("Class Sessions", UniversityClassSession),
            ("Academic Calendar", UniversityAcademicCalendarEvent),
            ("Program Plan", UniversityProgramPlanEntry),
            ("Elective Pools", UniversityElectivePoolEntry),
            ("Notes", UniversityDatasetNote),
        )
        dataset_tables = [
            {
                "sheet": sheet,
                "count": model.objects.count(),
                "url": reverse(
                    f"admin:{model._meta.app_label}_{model._meta.model_name}_changelist"
                ),
            }
            for sheet, model in dataset_models
        ]
        ctx.update(
            page_title="Admin Dashboard",
            active_nav="dashboard",
            nav_items=ADMIN_NAV,
            total_users=account_counts["total_users"],
            catalog_course_count=CourseCatalogEntry.objects.count(),
            school_count=CourseSchool.objects.count(),
            department_count=UniversityDepartment.objects.count(),
            student_count=account_counts["student_accounts"],
            faculty_count=account_counts["faculty_accounts"],
            dataset_tables=dataset_tables,
        )
        return ctx


class FacultyDashboardView(RoleRequiredMixin, TemplateView):
    """Screen #8 Faculty Dashboard (Overview) — chrome only this week."""

    allowed_role = "faculty"
    template_name = "portal/dashboard_faculty.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        faculty_profile = (
            UniversityFaculty.objects.filter(user=self.request.user)
            .select_related("school", "department")
            .prefetch_related("courses_assigned__department")
            .first()
        )
        faculty_nav = faculty_nav_for(self.request.user)
        ctx.update(
            page_title="Faculty Dashboard",
            active_nav="dashboard",
            nav_items=faculty_nav,
            faculty_profile=faculty_profile,
            owned_courses=self.request.user.owned_courses.all(),
            assigned_sections=(
                faculty_profile.sections.select_related("course", "offered_course", "room")
                .prefetch_related("assigned_students")
                if faculty_profile
                else []
            ),
            faculty_schedule=(
                faculty_profile.schedule_timings.select_related(
                    "course", "offered_course", "room"
                )
                if faculty_profile
                else []
            ),
            upcoming_sessions=(
                faculty_profile.class_sessions.select_related(
                    "offered_course", "room"
                ).filter(date__gte=timezone.localdate()).order_by("date")
                if faculty_profile
                else []
            ),
        )
        return ctx


class StudentDashboardView(RoleRequiredMixin, TemplateView):
    """Screen #15 Student Dashboard (Home) — chrome only this week."""

    allowed_role = "student"
    template_name = "portal/dashboard_student.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        student_profile = (
            UniversityStudent.objects.filter(user=self.request.user)
            .select_related("school", "department", "program", "advisor_faculty")
            .prefetch_related("completed_courses")
            .first()
        )
        student_user = self.request.user
        ctx.update(
            page_title="Student Dashboard",
            active_nav="dashboard",
            nav_items=STUDENT_NAV,
            student_profile=student_profile,
            student_course_count=student_user.enrollments.count(),
            student_conversation_count=student_user.conversations.count(),
            student_pending_evaluation_count=student_user.evaluations.filter(
                status="pending"
            ).count(),
            is_trial_profile=bool(
                student_profile
                and student_profile.current_term.startswith("DEMO DATA:")
            ),
        )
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
        nav_items = (
            faculty_nav_for(self.request.user)
            if self.request.user.role == "faculty"
            else NAV_BY_ROLE.get(self.request.user.role, [])
        )
        ctx.update(page_title="Settings", active_nav="settings", nav_items=nav_items)
        if self.request.user.is_admin_role:
            try:
                ctx["database_counts"] = _admin_database_counts()
            except DatabaseError:
                logger.exception("Unable to load admin database counts")
                ctx["database_counts_error"] = True
        return ctx


class AdminDatabaseCheckView(RoleRequiredMixin, View):
    """Run a read-only query against the configured database for admins."""

    allowed_role = "admin"

    def post(self, request):
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchone()
        except DatabaseError:
            logger.exception("Admin database connectivity check failed")
            messages.error(
                request,
                "Database check failed. Verify the production database URL and database availability.",
            )
        else:
            host = connection.settings_dict.get("HOST") or "local"
            is_neon = "neon.tech" in host.lower()
            if is_neon:
                database_type = "Neon PostgreSQL"
            elif connection.vendor == "postgresql":
                database_type = "PostgreSQL"
            else:
                database_type = connection.vendor
            messages.success(
                request,
                f"Database connection succeeded: {database_type} at {host}.",
            )
        return redirect("portal:settings")


class AdminSecretsView(RoleRequiredMixin, TemplateView):
    """
    Admin "Secrets" screen — upload a .env-style file to set/update the
    app's upgradeable secrets (portal.secrets.SECRETS_ALLOWLIST), encrypted
    at rest. Lists each allowlisted name's configured/not-configured status
    and who/when it was last set — never the decrypted value itself.
    """

    allowed_role = "admin"
    template_name = "portal/admin_secrets.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        records = {rec.name: rec for rec in AppSecret.objects.all()}
        rows = [
            {
                "name": name,
                "configured": name in records,
                "updated_at": records[name].updated_at if name in records else None,
                "updated_by": records[name].updated_by if name in records else None,
            }
            for name in sorted(SECRETS_ALLOWLIST)
        ]
        encryption_ready = bool(getattr(settings, "SECRETS_ENCRYPTION_KEY", ""))
        ctx.update(
            page_title="Secrets",
            active_nav="secrets",
            nav_items=ADMIN_NAV,
            rows=rows,
            encryption_ready=encryption_ready,
        )
        return ctx


class AdminSecretsUploadView(RoleRequiredMixin, View):
    """
    POST-only: accepts an uploaded .env-style file, parses KEY=VALUE lines,
    and stores each allowlisted, non-empty value via portal.secrets.set_secret
    (encrypted). Values that aren't on the allowlist are skipped — never
    written anywhere, never echoed back. Logs an AuditLog entry naming which
    keys changed, never their values.
    """

    allowed_role = "admin"

    def post(self, request):
        upload = request.FILES.get("env_file")
        if not upload:
            messages.error(request, "Choose a .env file to upload first.")
            return redirect("portal:admin_secrets")
        # A raw request.FILES upload, not a ModelForm field, so
        # accounts.validators doesn't apply automatically — a real .env
        # file is at most a few KB; reject anything wildly larger before
        # ever calling .read() on it (Week 11 security pass).
        if upload.size > 256 * 1024:
            messages.error(request, "That file is too large to be a real .env file.")
            return redirect("portal:admin_secrets")

        try:
            raw = upload.read().decode("utf-8")
        except UnicodeDecodeError:
            messages.error(request, "That file isn't valid UTF-8 text — is it really a .env file?")
            return redirect("portal:admin_secrets")

        parsed: dict[str, str] = {}
        for line in raw.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            parsed[key] = value  # last occurrence of a repeated key wins

        updated: list[str] = []
        skipped: list[str] = []
        unrecognized: list[str] = []

        for key, value in parsed.items():
            if key not in SECRETS_ALLOWLIST:
                unrecognized.append(key)
            elif not value:
                skipped.append(key)
            else:
                updated.append(key)

        if not updated:
            messages.warning(request, "No recognized, non-empty secret values found in that file.")
        else:
            try:
                for key in updated:
                    set_secret(key, parsed[key], updated_by=request.user)
            except SecretsEncryptionNotConfiguredError:
                messages.error(
                    request,
                    "SECRETS_ENCRYPTION_KEY isn't set on this server yet — nothing was saved. "
                    "See the API Keys Guide, section 8, then try again.",
                )
                return redirect("portal:admin_secrets")

            AuditLog.objects.create(
                actor=request.user,
                action="secrets_updated",
                target_type="AppSecret",
                target_id="",
                detail={"updated": updated, "skipped": skipped, "unrecognized": unrecognized},
            )
            messages.success(request, f"Saved {len(updated)} secret(s): {', '.join(updated)}.")

        if skipped:
            messages.warning(request, f"Skipped (empty value): {', '.join(skipped)}.")
        if unrecognized:
            messages.warning(request, f"Ignored (not a recognized key): {', '.join(unrecognized)}.")

        return redirect("portal:admin_secrets")
