"""
scheduler.views — Week 8 screens: Admin Buildings & Rooms (#71), Admin
Scheduler Setup (#72), Admin Scheduling Agent assignment (#73), Faculty
Exam & Routine Constraints Upload (#74), Scheduling Agent pre-check
queue (#75) — plus Week 9's Admin Conflict Report & Solver (#76) and
Admin Published Schedule (#77), which finally consume the
queued_for_solve queue #75's "Approve" action fills.
"""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import models, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import CreateView, ListView, UpdateView

from accounts.mixins import RoleRequiredMixin
from courses.models import Course, CourseCatalogEntry
from university_data.models import (
    UniversityClassSession,
    UniversityFaculty,
    UniversityScheduleTiming,
)

from .forms import (
    AgentReturnForm,
    BlackoutPeriodForm,
    ExamConstraintForm,
    HistoricalDatasetUploadForm,
    RoomForm,
    RoomRequestForm,
    RunSolverForm,
    SchedulingAgentAssignmentForm,
    TimeSlotForm,
)
from .mixins import SchedulingAgentRequiredMixin
from .models import (
    BlackoutPeriod,
    Building,
    ConflictReport,
    ExamConstraint,
    HistoricalDataset,
    PublishedSchedule,
    Room,
    RoomRequest,
    SchedulingAgentAssignment,
    SolverRun,
    TimeSlot,
)
from .signals import constraint_returned
from .exam_requests import exam_rows_for, preview_for_constraint
from .solver import publish_exam_period, run_solver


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
            "course", "catalog_course", "preferred_time_slot", "preferred_building"
        )

    def get_context_data(self, **kwargs):
        from portal.views import faculty_nav_for

        ctx = super().get_context_data(**kwargs)
        ctx.update(
            page_title="Exam & Routine Constraints",
            active_nav="constraints",
            nav_items=faculty_nav_for(self.request.user),
        )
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
        course_key = self.request.GET.get("course")
        if course_key:
            if course_key.startswith("catalog:"):
                course_id = course_key.partition(":")[2]
                if course_id:
                    initial["course_selection"] = course_key
                    faculty = UniversityFaculty.objects.filter(
                        user=self.request.user, courses_assigned__course_id=course_id
                    ).first()
                    if faculty:
                        initial["min_capacity"] = faculty.student_enrollments.filter(
                            course_id=course_id
                        ).count()
            elif course_key.isdecimal():
                course = Course.objects.filter(pk=course_key, owner=self.request.user).first()
                if course is not None:
                    initial["course_selection"] = course_key
                    initial["min_capacity"] = course.enrollments.count()
        return initial

    def form_valid(self, form):
        form.instance.submitted_by = self.request.user
        selected_course = form.cleaned_data["course_selection"]
        response = super().form_valid(form)
        course_code = (
            selected_course.course_id
            if isinstance(selected_course, CourseCatalogEntry)
            else selected_course.code
        )
        messages.success(self.request, f"Constraint submitted for {course_code}.")
        return response

    def get_success_url(self):
        return reverse("scheduler:faculty_constraint_list")

    def get_context_data(self, **kwargs):
        from portal.views import faculty_nav_for

        ctx = super().get_context_data(**kwargs)
        ctx.update(
            page_title="Submit Exam & Routine Constraint",
            active_nav="constraints",
            nav_items=faculty_nav_for(self.request.user),
        )
        return ctx


class FacultyRoomRequestListView(RoleRequiredMixin, ListView):
    allowed_role = "faculty"
    template_name = "scheduler/faculty_room_requests.html"
    context_object_name = "room_requests"

    def get_queryset(self):
        return RoomRequest.objects.filter(faculty=self.request.user).select_related(
            "course", "catalog_course", "room__floor__building"
        )

    def get_context_data(self, **kwargs):
        from portal.views import faculty_nav_for

        ctx = super().get_context_data(**kwargs)
        ctx.update(
            page_title="Room Requests",
            active_nav="room_requests",
            nav_items=faculty_nav_for(self.request.user),
        )
        return ctx


class FacultyRoomRequestCreateView(RoleRequiredMixin, CreateView):
    allowed_role = "faculty"
    model = RoomRequest
    form_class = RoomRequestForm
    template_name = "scheduler/faculty_room_request_form.html"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["user"] = self.request.user
        return kwargs

    def form_valid(self, form):
        form.instance.faculty = self.request.user
        messages.success(self.request, "Room request submitted for review.")
        return super().form_valid(form)

    def get_success_url(self):
        return reverse("scheduler:faculty_room_request_list")

    def get_context_data(self, **kwargs):
        from portal.views import faculty_nav_for

        ctx = super().get_context_data(**kwargs)
        ctx.update(
            page_title="Request a Room",
            active_nav="room_requests",
            nav_items=faculty_nav_for(self.request.user),
        )
        return ctx


# ---------------------------------------------------------------------
# Scheduling Agent — pre-check queue (#75)
# ---------------------------------------------------------------------


def _agent_queue_queryset(user):
    assignments = SchedulingAgentAssignment.objects.filter(agent=user, active=True).select_related(
        "department"
    )
    department_ids = [assignment.department_id for assignment in assignments if assignment.department_id]
    department_codes = [
        assignment.department.code for assignment in assignments if assignment.department_id
    ]
    faculty_ids = [assignment.faculty_id for assignment in assignments if assignment.faculty_id]
    return (
        ExamConstraint.objects.filter(status=ExamConstraint.Status.PENDING_AGENT_REVIEW)
        .filter(
            models.Q(course__department_id__in=department_ids)
            | models.Q(catalog_course__department__code__in=department_codes)
            | models.Q(submitted_by_id__in=faculty_ids)
        )
        .select_related("course", "catalog_course", "submitted_by")
    )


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

    def get_queryset(self):
        return _agent_queue_queryset(self.request.user).order_by("-created_at")

    def get_context_data(self, **kwargs):
        from portal.views import faculty_nav_for

        ctx = super().get_context_data(**kwargs)
        # Each pending submission gets the conflict checker's verdict next to it.
        previews = {}
        for constraint in ctx["constraints"]:
            constraint.checker = preview_for_constraint(constraint)
            previews[constraint.pk] = constraint.checker
        ctx.update(
            page_title="Scheduling Agent Queue",
            active_nav="agent_queue",
            nav_items=faculty_nav_for(self.request.user),
            return_form=AgentReturnForm(),
            checker_previews=previews,
        )
        return ctx


class SchedulingAgentApproveView(SchedulingAgentRequiredMixin, View):
    def post(self, request, pk, *args, **kwargs):
        constraint = get_object_or_404(_agent_queue_queryset(request.user), pk=pk)
        constraint.status = ExamConstraint.Status.QUEUED_FOR_SOLVE
        constraint.reviewed_by = request.user
        constraint.reviewed_at = timezone.now()
        constraint.save(update_fields=["status", "reviewed_by", "reviewed_at"])
        messages.success(request, f"{constraint.course_code} queued for solve.")
        return redirect("scheduler:agent_queue")


class SchedulingAgentReturnView(SchedulingAgentRequiredMixin, View):
    def post(self, request, pk, *args, **kwargs):
        constraint = get_object_or_404(_agent_queue_queryset(request.user), pk=pk)
        form = AgentReturnForm(request.POST)
        if form.is_valid():
            constraint.status = ExamConstraint.Status.RETURNED_FOR_CORRECTION
            constraint.agent_note = form.cleaned_data["note"]
            constraint.reviewed_by = request.user
            constraint.reviewed_at = timezone.now()
            constraint.save(update_fields=["status", "agent_note", "reviewed_by", "reviewed_at"])
            transaction.on_commit(
                lambda constraint=constraint: constraint_returned.send(
                    sender=None, constraint=constraint
                )
            )
            messages.success(request, f"{constraint.course_code} returned to Faculty for correction.")
        else:
            messages.error(request, "A note is required when returning a submission.")
        return redirect("scheduler:agent_queue")


# ---------------------------------------------------------------------
# Admin — Conflict Report & Solver (#76, Week 9)
# ---------------------------------------------------------------------


class AdminConflictSolverView(RoleRequiredMixin, View):
    """
    One screen: pick an exam period that has at least one
    queued_for_solve constraint and "Run Solver" it (scheduler.solver.
    run_solver — see that module for exactly what's hard vs soft), then
    review the most recent runs and any ConflictReport rows they left
    unresolved. Resolving a conflict here is a record of what the Admin
    did about it (accepted the suggestion / reassigned it by hand
    elsewhere) — it does not itself move anything; a changed placement
    only ever comes from running the solver again.
    """

    allowed_role = "admin"
    template_name = "scheduler/admin_conflict_solver.html"

    def _exam_period_choices(self):
        periods = (
            ExamConstraint.objects.filter(status=ExamConstraint.Status.QUEUED_FOR_SOLVE)
            .values_list("exam_period", flat=True)
            .distinct()
            .order_by("exam_period")
        )
        return [(p, p) for p in periods]

    def get(self, request, *args, **kwargs):
        from portal.views import ADMIN_NAV

        queued_counts = (
            ExamConstraint.objects.filter(status=ExamConstraint.Status.QUEUED_FOR_SOLVE)
            .values("exam_period")
            .annotate(count=models.Count("id"))
            .order_by("exam_period")
        )
        runs = (
            SolverRun.objects.exclude(run_id__startswith="DEMO-SNAPSHOT-")
            .select_related("triggered_by")
            .all()[:10]
        )
        demo_runs = (
            SolverRun.objects.filter(run_id__startswith="DEMO-SNAPSHOT-")
            .select_related("triggered_by")
            .order_by("-triggered_at")
        )
        open_conflicts = (
            ConflictReport.objects.filter(resolved=False)
            .select_related("course_a", "course_b", "catalog_course_a", "catalog_course_b", "solver_run")
            .order_by("-created_at")
        )
        resolved_conflicts = (
            ConflictReport.objects.filter(resolved=True)
            .select_related("course_a", "course_b", "catalog_course_a", "catalog_course_b", "solver_run")
            .order_by("-created_at")[:15]
        )
        choices = self._exam_period_choices()
        ctx = {
            "page_title": "Conflict Report & Solver",
            "active_nav": "conflicts",
            "nav_items": ADMIN_NAV,
            "queued_counts": queued_counts,
            "runs": runs,
            "demo_runs": demo_runs,
            "open_conflicts": open_conflicts,
            "resolved_conflicts": resolved_conflicts,
            "run_solver_form": RunSolverForm(exam_period_choices=choices) if choices else None,
        }
        return render(request, self.template_name, ctx)

    def post(self, request, *args, **kwargs):
        choices = self._exam_period_choices()
        form = RunSolverForm(request.POST, exam_period_choices=choices)
        if form.is_valid():
            run = run_solver(form.cleaned_data["exam_period"], triggered_by=request.user)
            messages.success(
                request,
                f"Solver run complete for {run.exam_period}: {run.scheduled_count} scheduled, "
                f"{run.unsolvable_count} unsolvable, {run.conflict_count} flagged conflict(s).",
            )
        else:
            messages.error(request, "Pick a valid exam period — one with constraints queued for solve.")
        return redirect("scheduler:admin_conflict_solver")


class AdminConflictResolveView(RoleRequiredMixin, View):
    allowed_role = "admin"

    def post(self, request, pk, *args, **kwargs):
        conflict = get_object_or_404(ConflictReport, pk=pk)
        action = request.POST.get("resolution_action")
        if action not in ("accepted", "manual"):
            messages.error(request, "Choose how this conflict was resolved.")
            return redirect("scheduler:admin_conflict_solver")
        conflict.resolved = True
        conflict.resolution_action = action
        conflict.save(update_fields=["resolved", "resolution_action"])
        messages.success(request, "Conflict marked resolved.")
        return redirect("scheduler:admin_conflict_solver")


# ---------------------------------------------------------------------
# Admin — Published Schedule (#77, Week 9)
# ---------------------------------------------------------------------


class AdminPublishedScheduleView(RoleRequiredMixin, View):
    """
    Review every drafted (is_locked=False) and already-locked
    (is_locked=True) placement, grouped by exam period, and "Publish
    Final Exam Routine" one period at a time (scheduler.solver.
    publish_exam_period) — the H8 moment: from here on, a re-solve of
    that period can never move these rows.
    """

    allowed_role = "admin"
    template_name = "scheduler/admin_published_schedule.html"

    def get(self, request, *args, **kwargs):
        from portal.views import ADMIN_NAV

        entries = PublishedSchedule.objects.select_related(
            "course", "catalog_course", "room__floor__building", "time_slot"
        ).order_by("time_slot__exam_period", "time_slot__date", "time_slot__start_time")
        by_period: dict[str, dict] = {}
        for e in entries:
            period = e.time_slot.exam_period
            bucket = by_period.setdefault(period, {"entries": [], "has_draft": False})
            bucket["entries"].append(e)
            if not e.is_locked:
                bucket["has_draft"] = True
        ctx = {
            "page_title": "Published Schedule",
            "active_nav": "published",
            "nav_items": ADMIN_NAV,
            "periods": sorted(by_period.items()),
        }
        return render(request, self.template_name, ctx)

    def post(self, request, *args, **kwargs):
        exam_period = request.POST.get("exam_period", "").strip()
        if not exam_period:
            messages.error(request, "No exam period given.")
            return redirect("scheduler:admin_published_schedule")
        count = publish_exam_period(exam_period, published_by=request.user)
        if count:
            noun = "entry" if count == 1 else "entries"
            messages.success(request, f"Published and locked {count} exam {noun} for {exam_period}.")
        else:
            messages.info(request, f"Nothing to publish for {exam_period} — run the solver first.")
        return redirect("scheduler:admin_published_schedule")


# ---------------------------------------------------------------------
# My Schedule — any role (#78, Week 10)
# ---------------------------------------------------------------------


class MyPublishedScheduleView(LoginRequiredMixin, View):
    """
    The screen notifications.signals.schedule_published actually links
    to (Week 10). Unlike AdminPublishedScheduleView, this is read-only,
    shows only locked (is_locked=True) entries — a draft is a solver
    proposal, not a schedule a student or faculty member should act on
    yet — and is scoped to the signed-in user: an Admin sees every
    locked entry, a Faculty member sees only their own courses', a
    Student sees only their enrolled courses'.
    """

    template_name = "scheduler/my_schedule.html"

    def get(self, request, *args, **kwargs):
        from portal.views import NAV_BY_ROLE, faculty_nav_for

        qs = PublishedSchedule.objects.filter(is_locked=True).select_related(
            "course", "catalog_course", "room__floor__building", "time_slot"
        )
        if request.user.role == "faculty":
            if UniversityFaculty.objects.filter(user=request.user).exists():
                qs = qs.filter(
                    models.Q(course__owner=request.user)
                    | models.Q(catalog_course__assigned_faculty__user=request.user)
                )
            else:
                qs = qs.filter(course__owner=request.user)
        elif request.user.role == "student":
            from courses.models import Enrollment
            from university_data.models import UniversityStudent

            local_course_ids = Enrollment.objects.filter(student=request.user).values_list(
                "course_id", flat=True
            )
            catalog_course_ids = UniversityStudent.objects.filter(
                user=request.user
            ).values_list("enrollment_records__course_id", flat=True)
            qs = qs.filter(
                models.Q(course_id__in=local_course_ids)
                | models.Q(catalog_course_id__in=catalog_course_ids)
            )
        # Admin sees every locked entry — no further filter.
        entries = qs.order_by("time_slot__date", "time_slot__start_time")
        faculty_profile = (
            UniversityFaculty.objects.filter(user=request.user).first()
            if request.user.role == "faculty"
            else None
        )
        ctx = {
            "page_title": "My Schedule",
            "active_nav": "schedule",
            "nav_items": (
                faculty_nav_for(request.user)
                if request.user.role == "faculty"
                else NAV_BY_ROLE.get(request.user.role, [])
            ),
            "entries": entries,
            "exam_rows": exam_rows_for(request.user),
            "routine_entries": (
                UniversityScheduleTiming.objects.filter(faculty=faculty_profile)
                .select_related("course", "offered_course", "room")
                if faculty_profile
                else []
            ),
            "class_sessions": (
                UniversityClassSession.objects.filter(
                    faculty=faculty_profile, date__gte=timezone.localdate()
                ).select_related("offered_course", "room")
                if faculty_profile
                else []
            ),
        }
        return render(request, self.template_name, ctx)
