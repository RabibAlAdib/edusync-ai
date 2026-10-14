from django.contrib import messages
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views import View
from django.views.generic import CreateView, ListView, UpdateView

from accounts.mixins import RoleRequiredMixin
from portal.views import FACULTY_NAV, STUDENT_NAV

from .forms import CourseForm
from .models import Course, Enrollment


# ---------------------------------------------------------------------
# Faculty — Courses (#9): list own courses, add/edit, toggle visibility,
# set release date. FR-005: a Faculty user may only view/modify courses
# they own — every queryset here is scoped to request.user.
# ---------------------------------------------------------------------


class FacultyCourseListView(RoleRequiredMixin, ListView):
    allowed_role = "faculty"
    template_name = "courses/faculty_course_list.html"
    context_object_name = "courses"

    def get_queryset(self):
        return Course.objects.filter(owner=self.request.user)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(page_title="Courses", active_nav="courses", nav_items=FACULTY_NAV)
        return ctx


class FacultyCourseCreateView(RoleRequiredMixin, CreateView):
    allowed_role = "faculty"
    model = Course
    form_class = CourseForm
    template_name = "courses/faculty_course_form.html"

    def form_valid(self, form):
        form.instance.owner = self.request.user
        form.instance.department = self.request.user.department
        if form.instance.department is None:
            form.add_error(
                None,
                "Your account has no Department set — ask an Admin to assign one "
                "before creating a course.",
            )
            return self.form_invalid(form)
        messages.success(self.request, f"Course {form.instance.code} created.")
        return super().form_valid(form)

    def get_success_url(self):
        return reverse("courses:faculty_list")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(page_title="Add Course", active_nav="courses", nav_items=FACULTY_NAV)
        return ctx


class FacultyCourseUpdateView(RoleRequiredMixin, UpdateView):
    allowed_role = "faculty"
    model = Course
    form_class = CourseForm
    template_name = "courses/faculty_course_form.html"

    def get_queryset(self):
        # FR-005: scoping the queryset to the owner, not just checking
        # after the fact, means another Faculty member's course 404s
        # instead of leaking whether that course code exists.
        return Course.objects.filter(owner=self.request.user)

    def form_valid(self, form):
        messages.success(self.request, f"Course {form.instance.code} updated.")
        return super().form_valid(form)

    def get_success_url(self):
        return reverse("courses:faculty_list")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(page_title="Edit Course", active_nav="courses", nav_items=FACULTY_NAV)
        return ctx


# ---------------------------------------------------------------------
# Student — My Courses / Enrollment (#16): browse visible+released
# courses, enroll, and see My Courses.
# ---------------------------------------------------------------------


class StudentCourseBrowseView(RoleRequiredMixin, ListView):
    """Courses the student can enroll in: visible, released, not already enrolled."""

    allowed_role = "student"
    template_name = "courses/student_course_browse.html"
    context_object_name = "courses"

    def get_queryset(self):
        enrolled_ids = Enrollment.objects.filter(student=self.request.user).values_list(
            "course_id", flat=True
        )
        candidates = Course.objects.filter(is_student_visible=True).exclude(id__in=enrolled_ids)
        # is_visible_to_students() also checks release_date, which isn't a
        # plain queryset filter (it's "today" at request time) — filter in
        # Python over an already-narrow queryset rather than duplicate the
        # date logic as a second source of truth.
        return [c for c in candidates if c.is_visible_to_students()]

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(page_title="Browse Courses", active_nav="courses", nav_items=STUDENT_NAV)
        return ctx


class StudentMyCoursesView(RoleRequiredMixin, ListView):
    allowed_role = "student"
    template_name = "courses/student_my_courses.html"
    context_object_name = "enrollments"

    def get_queryset(self):
        return Enrollment.objects.filter(student=self.request.user).select_related("course")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(page_title="My Courses", active_nav="courses", nav_items=STUDENT_NAV)
        return ctx


class EnrollView(RoleRequiredMixin, View):
    allowed_role = "student"

    def post(self, request, pk):
        course = get_object_or_404(Course, pk=pk)
        if not course.is_visible_to_students():
            # Not browsable -> not enrollable, even by a direct POST.
            raise Http404
        Enrollment.objects.get_or_create(student=request.user, course=course)
        messages.success(request, f"Enrolled in {course.code}.")
        return redirect("courses:student_my_courses")
