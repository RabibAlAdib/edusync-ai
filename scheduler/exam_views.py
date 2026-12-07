"""
scheduler.exam_views — screens for the Exam & Classroom Conflict Resolver.

Faculty   /faculty/exam-requests/       ask for an exam room, see the answer
Agent     /agent/exam-requests/         review what the checker found, book it
Admin     /scheduler-admin/free-slots/  which rooms are free, at what slot
Admin     /scheduler-admin/timetable-check/  every clash in the timetable + validator report
"""

from __future__ import annotations

import datetime as dt

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views import View

from accounts.mixins import RoleRequiredMixin
from university_data.models import UniversityFaculty, UniversityOffering

from . import exam_requests
from .conflict_checker import free_room_matrix, free_rooms_at, timetable_conflicts
from .exam_forms import AgentReturnNoteForm, ExamRoomRequestForm, FreeRoomSearchForm
from .exam_models import ExamBooking, ExamRoomRequest
from .models import ConflictReport, SchedulingAgentAssignment
from .timeslots import slot_label
from .validator import validate_all_bookings


class AgentOrAdminMixin(LoginRequiredMixin, UserPassesTestMixin):
    """An admin, or a faculty member who holds an active scheduling-agent assignment."""

    login_url = "/accounts/login/"

    def test_func(self):
        user = self.request.user
        if not user.is_authenticated:
            return False
        if user.role == "admin":
            return True
        return SchedulingAgentAssignment.objects.filter(agent=user, active=True).exists()

    def nav(self):
        from portal.views import ADMIN_NAV, faculty_nav_for

        return ADMIN_NAV if self.request.user.role == "admin" else faculty_nav_for(self.request.user)


def _agent_scope(user):
    """Exam requests this person may review."""
    qs = ExamRoomRequest.objects.select_related("offering__course", "requested_by")
    if user.role == "admin":
        return qs
    assignments = SchedulingAgentAssignment.objects.filter(agent=user, active=True).select_related(
        "department"
    )
    codes = [a.department.code for a in assignments if a.department_id]
    faculty_ids = [a.faculty_id for a in assignments if a.faculty_id]
    return qs.filter(Q(offering__course__department__code__in=codes) | Q(requested_by_id__in=faculty_ids))


# ---------------------------------------------------------------------
# Faculty
# ---------------------------------------------------------------------


class FacultyExamRequestListView(RoleRequiredMixin, View):
    allowed_role = "faculty"
    template_name = "scheduler/faculty_exam_requests.html"

    def get(self, request):
        from portal.views import faculty_nav_for

        requests_ = (
            ExamRoomRequest.objects.filter(requested_by=request.user)
            .select_related("offering__course", "requested_by")
            .prefetch_related("bookings")
        )
        ctx = {
            "page_title": "Exam Room Requests",
            "active_nav": "exam_requests",
            "nav_items": faculty_nav_for(request.user),
            "exam_requests": requests_,
            "report_request_id": request.GET.get("report", ""),
        }
        return render(request, self.template_name, ctx)


class FacultyExamRequestCreateView(RoleRequiredMixin, View):
    allowed_role = "faculty"
    template_name = "scheduler/faculty_exam_request_form.html"

    def _form(self, request, data=None):
        profile = UniversityFaculty.objects.filter(user=request.user).first()
        return ExamRoomRequestForm(data, user=request.user, faculty_profile=profile)

    def _render(self, request, form):
        from portal.views import faculty_nav_for

        ctx = {
            "page_title": "Request an Exam Room",
            "active_nav": "exam_requests",
            "nav_items": faculty_nav_for(request.user),
            "form": form,
            "has_profile": UniversityFaculty.objects.filter(user=request.user).exists(),
        }
        return render(request, self.template_name, ctx)

    def get(self, request):
        return self._render(request, self._form(request))

    def post(self, request):
        form = self._form(request, request.POST)
        if not form.is_valid():
            return self._render(request, form)
        offering = get_object_or_404(UniversityOffering, pk=form.cleaned_data["offering"])
        req = exam_requests.submit_request(
            request.user,
            offering,
            form.cleaned_data["sections"],
            form.cleaned_data["exam_type"],
            form.cleaned_data["window_start"],
            form.cleaned_data["window_end"],
        )
        if req.status == ExamRoomRequest.Status.NO_SLOT:
            messages.warning(request, req.checker_note)
        else:
            messages.success(request, f"Checker found a free slot: {req.slot_text}. Waiting for the agent.")
        return redirect(
            f"{reverse('scheduler:faculty_exam_requests')}?report={req.pk}#request-{req.pk}"
        )


class FacultyExamRequestActionView(RoleRequiredMixin, View):
    allowed_role = "faculty"

    def post(self, request, pk, action):
        req = get_object_or_404(ExamRoomRequest, pk=pk, requested_by=request.user)
        if action == "cancel":
            exam_requests.cancel_request(req)
            messages.success(request, "Request cancelled and rooms released.")
        elif action == "recheck":
            exam_requests.recheck_request(req)
            messages.info(request, req.checker_note)
        return redirect("scheduler:faculty_exam_requests")


# ---------------------------------------------------------------------
# Scheduling agent (or admin)
# ---------------------------------------------------------------------


class AgentExamRequestsView(AgentOrAdminMixin, View):
    template_name = "scheduler/agent_exam_requests.html"

    def get(self, request):
        pending = _agent_scope(request.user).filter(
            status__in=[ExamRoomRequest.Status.SUBMITTED, ExamRoomRequest.Status.NO_SLOT]
        )
        decided = _agent_scope(request.user).filter(
            status__in=[ExamRoomRequest.Status.APPROVED, ExamRoomRequest.Status.RETURNED]
        )[:15]
        ctx = {
            "page_title": "Exam Room Requests (Agent)",
            "active_nav": "agent_exam" if request.user.role != "admin" else "exam_review",
            "nav_items": self.nav(),
            "pending": pending,
            "decided": decided,
            "return_form": AgentReturnNoteForm(),
        }
        return render(request, self.template_name, ctx)


class AgentExamRequestApproveView(AgentOrAdminMixin, View):
    def post(self, request, pk):
        req = get_object_or_404(_agent_scope(request.user), pk=pk)
        try:
            option_index = int(request.POST.get("option", 0))
        except ValueError:
            option_index = 0
        outcome = exam_requests.approve_request(req.pk, request.user, option_index)
        if outcome.ok:
            messages.success(request, outcome.message)
        else:
            detail = " ".join(str(v) for v in outcome.violations[:3])
            messages.error(request, f"Not booked. {outcome.message} {detail}".strip())
        return redirect("scheduler:agent_exam_requests")


class AgentExamRequestReturnView(AgentOrAdminMixin, View):
    def post(self, request, pk):
        req = get_object_or_404(_agent_scope(request.user), pk=pk)
        form = AgentReturnNoteForm(request.POST)
        if form.is_valid():
            exam_requests.return_request(req, request.user, form.cleaned_data["note"])
            messages.success(request, "Returned to the faculty member with your note.")
        else:
            messages.error(request, "A short note is required when returning a request.")
        return redirect("scheduler:agent_exam_requests")


# ---------------------------------------------------------------------
# Admin
# ---------------------------------------------------------------------


class AdminFreeSlotsView(RoleRequiredMixin, View):
    """Free rooms at a chosen date and slot, plus a weekly free-room matrix."""

    allowed_role = "admin"
    template_name = "scheduler/admin_free_slots.html"

    def get(self, request):
        from portal.views import ADMIN_NAV

        initial = {"date": timezone.localdate() + dt.timedelta(days=1), "slot": "S1"}
        form = FreeRoomSearchForm(request.GET or None, initial=initial)
        rooms = None
        searched = None
        if request.GET and form.is_valid():
            cd = form.cleaned_data
            rooms = free_rooms_at(
                cd["date"],
                cd["slot"],
                min_capacity=cd.get("min_capacity") or 0,
                building=cd.get("building") or "",
                room_type=cd.get("room_type") or "",
            )
            searched = {"date": cd["date"], "slot": slot_label(cd["slot"])}
        room_type = request.GET.get("matrix_type") or "Classroom"
        ctx = {
            "page_title": "Free Slots & Rooms",
            "active_nav": "free_slots",
            "nav_items": ADMIN_NAV,
            "form": form,
            "rooms": rooms,
            "searched": searched,
            "matrix": free_room_matrix(room_type),
            "matrix_type": room_type,
        }
        return render(request, self.template_name, ctx)


class AdminTimetableCheckView(RoleRequiredMixin, View):
    allowed_role = "admin"
    template_name = "scheduler/admin_timetable_check.html"

    def get(self, request):
        from portal.views import ADMIN_NAV

        conflicts = timetable_conflicts()
        report = validate_all_bookings()
        bookings = ExamBooking.objects.select_related("room", "request__offering__course")[:100]
        demo_conflict_reports = (
            ConflictReport.objects.filter(run_id__startswith="DEMO-SNAPSHOT-")
            .select_related("catalog_course_a", "catalog_course_b", "solver_run")
            .order_by("-created_at")
        )
        ctx = {
            "page_title": "Timetable & Exam Check",
            "active_nav": "timetable_check",
            "nav_items": ADMIN_NAV,
            "conflicts": conflicts,
            "total_conflicts": sum(group["count"] for group in conflicts.values()),
            "validator_report": report,
            "approved_count": ExamRoomRequest.objects.filter(status=ExamRoomRequest.Status.APPROVED).count(),
            "bookings": bookings,
            "demo_conflict_reports": demo_conflict_reports,
        }
        return render(request, self.template_name, ctx)
