"""
evaluation/views.py — Faculty review/approval screen + Student results
screen (Week 7; Custom Instruction.md rule #5 — "Suggested homework
scores are estimates. Faculty approve or override.").
"""

from __future__ import annotations

from django.contrib import messages
from django.db import transaction
from django.shortcuts import redirect
from django.utils import timezone
from django.views.generic import DetailView, TemplateView

from accounts.mixins import RoleRequiredMixin
from courses.models import Course
from portal.views import STUDENT_NAV, faculty_nav_for

from .forms import EvaluationReviewForm
from .models import Evaluation
from .signals import evaluation_reviewed


class FacultyEvaluationListView(RoleRequiredMixin, TemplateView):
    allowed_role = "faculty"
    template_name = "evaluation/faculty_list.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        courses = Course.objects.filter(owner=self.request.user)
        ctx.update(
            page_title="Evaluations",
            active_nav="evaluations",
            nav_items=faculty_nav_for(self.request.user),
            pending=Evaluation.objects.filter(
                course__in=courses, status=Evaluation.Status.PENDING
            ).select_related("student", "course"),
            reviewed=Evaluation.objects.filter(course__in=courses)
            .exclude(status=Evaluation.Status.PENDING)
            .select_related("student", "course")[:20],
        )
        return ctx


class FacultyEvaluationReviewView(RoleRequiredMixin, DetailView):
    """`final_score == ai_suggested_score` on save means the faculty member
    accepted the AI's figure as-is (status -> APPROVED); any other value
    they typed in means they overrode it (status -> OVERRIDDEN) — derived
    from what was actually submitted rather than asked as a separate
    choice, so there's no way for the two to disagree."""

    allowed_role = "faculty"
    template_name = "evaluation/faculty_review.html"
    context_object_name = "evaluation"

    def get_queryset(self):
        courses = Course.objects.filter(owner=self.request.user)
        return Evaluation.objects.filter(course__in=courses).select_related(
            "student", "course", "message"
        )

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        if "form" not in ctx:
            initial = {"final_score": self.object.final_score or self.object.ai_suggested_score}
            ctx["form"] = EvaluationReviewForm(instance=self.object, initial=initial)
        student_label = self.object.student.get_full_name() or self.object.student.username
        ctx.update(
            page_title=f"Review — {student_label}",
            active_nav="evaluations",
            nav_items=faculty_nav_for(self.request.user),
        )
        return ctx

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        form = EvaluationReviewForm(request.POST, instance=self.object)
        if form.is_valid():
            evaluation = form.save(commit=False)
            evaluation.status = (
                Evaluation.Status.APPROVED
                if evaluation.final_score == evaluation.ai_suggested_score
                else Evaluation.Status.OVERRIDDEN
            )
            evaluation.reviewed_by = request.user
            evaluation.reviewed_at = timezone.now()
            evaluation.save()
            transaction.on_commit(
                lambda evaluation=evaluation: evaluation_reviewed.send(
                    sender=None, evaluation=evaluation
                )
            )
            messages.success(request, "Evaluation reviewed.")
            return redirect("evaluation:faculty_list")
        return self.render_to_response(self.get_context_data(form=form))


class StudentAssignmentsView(RoleRequiredMixin, TemplateView):
    allowed_role = "student"
    template_name = "evaluation/student_assignments.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        own = Evaluation.objects.filter(student=self.request.user).select_related("course")
        ctx.update(
            page_title="Assignments",
            active_nav="assignments",
            nav_items=STUDENT_NAV,
            # Only reviewed results are shown with detail — a PENDING row's
            # AI-suggested score is an internal estimate for faculty, not a
            # grade to show the student (Custom Instruction.md rule #5).
            evaluations=own.exclude(status=Evaluation.Status.PENDING),
            pending_count=own.filter(status=Evaluation.Status.PENDING).count(),
        )
        return ctx
