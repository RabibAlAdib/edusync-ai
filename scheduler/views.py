"""
scheduler.views — Week 8 screens: Admin Buildings & Rooms (#71), Admin
Scheduler Setup (#72), Admin Scheduling Agent assignment (#73), Faculty
Exam & Routine Constraints Upload (#74), Scheduling Agent pre-check
queue (#75).

Per the module docstring in scheduler/models.py: this week is data
model + constraint *intake* only. Nothing here runs the CP-SAT solver,
writes a ConflictReport, or writes a PublishedSchedule row — those stay
Week 9. "Approve" on the Agent queue only advances ExamConstraint.status
to queued_for_solve; nothing consumes that queue yet.
"""

from __future__ import annotations

from django.contrib import messages
from django.db import models
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import CreateView, ListView, UpdateView

from accounts.mixins import RoleRequiredMixin
from courses.models import Course

from .forms import (
    BlackoutPeriodForm,
    ExamConstraintForm,
    HistoricalDatasetUploadForm,
    RoomForm,
    SchedulingAgentAssignmentForm,
    AgentReturnForm,
    TimeSlotForm,
)
from .mixins import SchedulingAgentRequiredMixin
from .models import (
    BlackoutPeriod,
    Building,
    ExamConstraint,
    HistoricalDataset,
    Room,
    SchedulingAgentAssignment,
    TimeSlot,
)


# ---------------------------------------------------------------------
# Admin — Buildings & Rooms (#71)
# ---------------------------------------------------------------------


class AdminBuildingsRoomsView(RoleRequiredMixin, ListView):
    """
    Campus summary (3 buildings, their floor/room counts — Spec §2.1)
    plus a filterable, paginated room table (?building=, ?room_type=,
    ?status=). "+ Add Room" opens AdminRoomCreateView; each row's "Edit"
    opens AdminRoomUpdateView.
    """

    allowed_role = "admin"
    template_name = "scheduler/admin_buildings_rooms.html"
    context_object_name = "rooms"
    paginate_by = 30

    def get_queryset(self):
        qs = Room.objects.select_related("floor__building", "department_affinity").order_by(
            "floor__building__code", "floor__floor_number", "room_number"
        )
        building = self.request.GET.get("building", "")
        room_type = self.request.GET.get("room_type", "")
        status = self.request.GET.get("status", "")
        if building:
            qs = qs.filter(floor__building_id=building)
        if room_type:
            qs = qs.filter(room_type=room_type)
        if status:
            qs = qs.filter(status=status)
        return qs

    def get_context_data(self, **kwargs):
        from portal.views import ADMIN_NAV

        ctx = super().get_context_data(**kwargs)
        buildings = Building.objects.annotate(
            floor_count=models.Count("floors", distinct=True),
            room_count=models.Count("floors__rooms", distinct=True),
        ).order_by("code")
        ctx.update(
            page_title="Buildings & Rooms",
            active_nav="buildings",
            nav_items=ADMIN_NAV,
            buildings=buildings,
            room_type_choices=Room.RoomType.choices,
            status_choices=Room.Status.choices,
            selected_building=self.request.GET.get("building", ""),
            selected_room_type=self.request.GET.get("room_type", ""),
            selected_status=self.request.GET.get("status", ""),
        )
        return ctx


class AdminRoomCreateView(RoleRequiredMixin, CreateView):
    allowed_role = "admin"
    model = Room
    form_class = RoomForm
    template_name = "scheduler/admin_room_form.html"

    def form_valid(self, form):
        messages.success(self.request, f"Room {form.instance} added.")
        return super().form_valid(form)

    def get_success_url(self):
        return reverse("scheduler:admin_buildings_rooms")

    def get_context_data(self, **kwargs):
        from portal.views import ADMIN_NAV

        ctx = super().get_context_data(**kwargs)
        ctx.update(page_title="Add Room", active_nav="buildings", nav_items=ADMIN_NAV)
        return ctx


class AdminRoomUpdateView(RoleRequiredMixin, UpdateView):
    allowed_role = "admin"
    model = Room
    form_class = RoomForm
    template_name = "scheduler/admin_room_form.html"

    def form_valid(self, form):
        messages.success(self.request, f"Room {form.instance} updated.")
        return super().form_valid(form)

    def get_success_url(self):
        return reverse("scheduler:admin_buildings_rooms")

    def get_context_data(self, **kwargs):
        from portal.views import ADMIN_NAV

        ctx = super().get_context_data(**kwargs)
        ctx.update(page_title="Edit Room", active_nav="buildings", nav_items=ADMIN_NAV)
        return ctx


# ---------------------------------------------------------------------
# Admin — Scheduler Setup (#72): Time Slots, Blackout Periods, and the
# Historical Dataset upload, one screen, three inline add-forms — same
# "list + inline add" pattern as accounts' Users & Departments screen.
# ---------------------------------------------------------------------


class AdminSchedulerSetupView(RoleRequiredMixin, ListView):
    allowed_role = "admin"
    template_name = "scheduler/admin_scheduler_setup.html"
    context_object_name = "time_slots"

    def get_queryset(self):
        return TimeSlot.objects.order_by("exam_period", "slot_index")

    def get_context_data(self, **kwargs):
        from portal.views import ADMIN_NAV

        ctx = super().get_context_data(**kwargs)
        ctx.update(
            page_title="Scheduler Setup",
            active_nav="scheduler_setup",
            nav_items=ADMIN_NAV,
            blackout_periods=BlackoutPeriod.objects.select_related("time_slot").order_by(
                "exam_period", "date"
            ),
            historical_datasets=HistoricalDataset.objects.select_related("uploaded_by"),
            time_slot_form=TimeSlotForm(),
            blackout_form=BlackoutPeriodForm(),
            dataset_form=HistoricalDatasetUploadForm(),
        )
        return ctx


class AdminTimeSlotCreateView(RoleRequiredMixin, View):
    """POST-only inline add, same convention as AdminDepartmentCreateView:
    a GET here is a stray request, so it just redirects back."""

    allowed_role = "admin"

    def get(self, request, *args, **kwargs):
        return redirect("scheduler:admin_scheduler_setup")

    def post(self, request, *args, **kwargs):
        form = TimeSlotForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, "Time slot added.")
        else:
            messages.error(
                request,
                "Couldn't add that time slot: "
                + " ".join(f"{field}: {', '.join(errs)}" for field, errs in form.errors.items()),
            )
        return redirect("scheduler:admin_scheduler_setup")


class AdminBlackoutPeriodCreateView(RoleRequiredMixin, View):
    allowed_role = "admin"

    def get(self, request, *args, **kwargs):
        return redirect("scheduler:admin_scheduler_setup")

    def post(self, request, *args, **kwargs):
        form = BlackoutPeriodForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, "Blackout period added.")
        else:
            messages.error(
                request,
                "Couldn't add that blackout period: "
                + " ".join(f"{field}: {', '.join(errs)}" for field, errs in form.errors.items()),
            )
        return redirect("scheduler:admin_scheduler_setup")


class AdminHistoricalDatasetUploadView(RoleRequiredMixin, View):
    allowed_role = "admin"

    def get(self, request, *args, **kwargs):
        return redirect("scheduler:admin_scheduler_setup")

    def post(self, request, *args, **kwargs):
        form = HistoricalDatasetUploadForm(request.POST, request.FILES)
        if form.is_valid():
            dataset = form.save(commit=False)
            dataset.uploaded_by = request.user
            dataset.save()
            messages.success(request, "Historical dataset uploaded.")
        else:
            messages.error(request, "Choose a file to upload.")
        return redirect("scheduler:admin_scheduler_setup")


# ---------------------------------------------------------------------
# Admin — Scheduling Agent assignment (#73, FR-054)
# ---------------------------------------------------------------------


class AdminAgentAssignmentListView(RoleRequiredMixin, ListView):
    allowed_role = "admin"
    template_name = "scheduler/admin_agent_assignments.html"
    context_object_name = "assignments"

    def get_queryset(self):
        return SchedulingAgentAssignment.objects.filter(active=True).select_related(
            "agent", "department", "faculty"
        )

    def get_context_data(self, **kwargs):
        from portal.views import ADMIN_NAV

        ctx = super().get_context_data(**kwargs)
        ctx.update(
            page_title="Scheduling Agent Assignments",
            active_nav="scheduler_setup",
            nav_items=ADMIN_NAV,
            assignment_form=SchedulingAgentAssignmentForm(),
        )
        return ctx


class AdminAgentAssignmentCreateView(RoleRequiredMixin, View):
    """
    Assign/reassign (#73): deactivates any prior *active* assignment for
    the same scope (same department, or same lone Faculty member) before
    saving the new one — so from the Admin's side, "reassign" reads as
    one action, not a separate delete-then-add.
    """

    allowed_role = "admin"

    def get(self, request, *args, **kwargs):
        return redirect("scheduler:admin_agent_assignments")

    def post(self, request, *args, **kwargs):
        form = SchedulingAgentAssignmentForm(request.POST)
        if form.is_valid():
            department = form.cleaned_data.get("department")
            faculty = form.cleaned_data.get("faculty")
            prior = SchedulingAgentAssignment.objects.filter(active=True)
            prior = prior.filter(department=department) if department else prior.filter(faculty=faculty)
            prior.update(active=False)

            assignment = form.save(commit=False)
            assignment.assigned_by = request.user
            assignment.save()
            messages.success(request, f"{assignment.agent} assigned as Scheduling Agent.")
        else:
            messages.error(
                request,
                "Couldn't save that assignment: "
                + " ".join(f"{field}: {', '.join(errs)}" for field, errs in form.errors.items()),
            )
        return redirect("scheduler:admin_agent_assignments")


class AdminAgentAssignmentDeactivateView(RoleRequiredMixin, View):
    """Ends one assignment without replacing it (no reassignment yet)."""

    allowed_role = "admin"

    def post(self, request, pk, *args, **kwargs):
        assignment = get_object_or_404(SchedulingAgentAssignment, pk=pk)
        assignment.active = False
        assignment.save(update_fields=["active"])
        messages.success(request, f"Ended {assignment.agent}'s Scheduling Agent assignment.")
        return redirect("scheduler:admin_agent_assignments")


# ---------------------------------------------------------------------
# Faculty — Exam & Routine Constraints Upload (#74)
# ---------------------------------------------------------------------


class FacultyConstraintListView(RoleRequiredMixin, ListView):
    allowed_role = "faculty"
    template_name = "scheduler/faculty_constraint_list.html"
    context_object_name = "constraints"

    def get_queryset(self):
        return ExamConstraint.objects.filter(submitted_by=self.request.user).select_related(
            "course", "preferred_time_slot", "preferred_building"
        )

    def get_context_data(self, **kwargs):
        from portal.views import FACULTY_NAV

        ctx = super().get_context_data(**kwargs)
        ctx.update(page_title="Exam & Routine Constraints", active_nav="constraints", nav_items=FACULTY_NAV)
        return ctx


class FacultyConstraintCreateView(RoleRequiredMixin, CreateView):
    allowed_role = "faculty"
    model = ExamConstraint
    form_class = ExamConstraintForm
    template_name = "scheduler/faculty_constraint_form.html"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def get_initial(self):
        initial = super().get_initial()
        course_id = self.request.GET.get("course")
        if course_id:
            initial["course"] = course_id
            course = Course.objects.filter(pk=course_id, owner=self.request.user).first()
            if course is not None:
                initial["min_capacity"] = course.enrollments.count()
        return initial

    def form_valid(self, form):
        form.instance.submitted_by = self.request.user
        messages.success(self.request, f"Constraint submitted for {form.instance.course.code}.")
        return super().form_valid(form)

    def get_success_url(self):
        return reverse("scheduler:faculty_constraint_list")

    def get_context_data(self, **kwargs):
        from portal.views import FACULTY_NAV

        ctx = super().get_context_data(**kwargs)
        ctx.update(
            page_title="Submit Exam & Routine Constraint",
            active_nav="constraints",
            nav_items=FACULTY_NAV,
        )
        return ctx


# ---------------------------------------------------------------------
# Scheduling Agent — pre-check queue (#75)
# ---------------------------------------------------------------------


class SchedulingAgentQueueView(SchedulingAgentRequiredMixin, ListView):
    """
    Every pending_agent_review ExamConstraint the requesting user is
    responsible for pre-checking — scoped by their active
    SchedulingAgentAssignment row(s): everything in an assigned
    Department, plus anything submitted by an assigned individual
    Faculty member (FR-054).
    """

    template_name = "scheduler/agent_queue.html"
    context_object_name = "constraints"

    def _scoped_assignments(self):
        return SchedulingAgentAssignment.objects.filter(agent=self.request.user, active=True)

    def get_queryset(self):
        assignments = self._scoped_assignments()
        department_ids = [a.department_id for a in assignments if a.department_id]
        faculty_ids = [a.faculty_id for a in assignments if a.faculty_id]
        qs = ExamConstraint.objects.filter(status=ExamConstraint.Status.PENDING_AGENT_REVIEW)
        qs = qs.filter(
            models.Q(course__department_id__in=department_ids) | models.Q(submitted_by_id__in=faculty_ids)
        )
        return qs.select_related("course", "submitted_by").order_by("-created_at")

    def get_context_data(self, **kwargs):
        from portal.views import FACULTY_NAV

        ctx = super().get_context_data(**kwargs)
        ctx.update(
            page_title="Scheduling Agent Queue",
            active_nav="agent_queue",
            nav_items=FACULTY_NAV,
            return_form=AgentReturnForm(),
        )
        return ctx


class SchedulingAgentApproveView(SchedulingAgentRequiredMixin, View):
    def post(self, request, pk, *args, **kwargs):
        constraint = get_object_or_404(
            ExamConstraint, pk=pk, status=ExamConstraint.Status.PENDING_AGENT_REVIEW
        )
        constraint.status = ExamConstraint.Status.QUEUED_FOR_SOLVE
        constraint.reviewed_by = request.user
        constraint.reviewed_at = timezone.now()
        constraint.save(update_fields=["status", "reviewed_by", "reviewed_at"])
        messages.success(request, f"{constraint.course.code} queued for solve.")
        return redirect("scheduler:agent_queue")


class SchedulingAgentReturnView(SchedulingAgentRequiredMixin, View):
    def post(self, request, pk, *args, **kwargs):
        constraint = get_object_or_404(
            ExamConstraint, pk=pk, status=ExamConstraint.Status.PENDING_AGENT_REVIEW
        )
        form = AgentReturnForm(request.POST)
        if form.is_valid():
            constraint.status = ExamConstraint.Status.RETURNED_FOR_CORRECTION
            constraint.agent_note = form.cleaned_data["note"]
            constraint.reviewed_by = request.user
            constraint.reviewed_at = timezone.now()
            constraint.save(update_fields=["status", "agent_note", "reviewed_by", "reviewed_at"])
            messages.success(request, f"{constraint.course.code} returned to Faculty for correction.")
        else:
            messages.error(request, "A note is required when returning a submission.")
        return redirect("scheduler:agent_queue")
