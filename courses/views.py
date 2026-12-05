from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views import View
from django.views.generic import CreateView, DetailView, ListView, UpdateView

from accounts.mixins import RoleRequiredMixin
from portal.views import NAV_BY_ROLE, STUDENT_NAV, faculty_nav_for
from university_data.models import UniversityFaculty, UniversitySection

from .forms import CourseForm
from .models import Course, CourseCatalogEntry, CourseDepartment, CourseSchool, Enrollment


class CourseCatalogListView(LoginRequiredMixin, ListView):
    """Searchable catalog of all university courses imported from the dataset."""

    template_name = "courses/course_catalog.html"
    context_object_name = "catalog_entries"
    paginate_by = 50
    login_url = "/accounts/login/"

    def get_queryset(self):
        queryset = CourseCatalogEntry.objects.select_related("department__school")
        query = self.request.GET.get("q", "").strip()
        if query:
            queryset = queryset.filter(
                Q(course_id__icontains=query)
                | Q(course_name__icontains=query)
                | Q(cooffered_with__icontains=query)
                | Q(prerequisite_course__icontains=query)
                | Q(department__code__icontains=query)
                | Q(department__school__title__icontains=query)
            )

        school = self.request.GET.get("school", "").strip()
        if school:
            queryset = queryset.filter(department__school__title=school)

        department = self.request.GET.get("department", "").strip()
        if department:
            if department.isdecimal():
                queryset = queryset.filter(department_id=int(department))
            else:
                queryset = queryset.none()

        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        selected_school = self.request.GET.get("school", "").strip()
        raw_department = self.request.GET.get("department", "").strip()
        selected_department = raw_department if raw_department.isdecimal() else ""

        departments = CourseDepartment.objects.select_related("school")
        if selected_school:
            departments = departments.filter(school__title=selected_school)

        context.update(
            page_title="University Course Catalog",
            active_nav="catalog",
            nav_items=NAV_BY_ROLE.get(self.request.user.role, []),
            schools=CourseSchool.objects.all(),
            departments=[
                {
                    "id": department.pk,
                    "label": str(department),
                    "selected": str(department.pk) == selected_department,
                }
                for department in departments
            ],
            search_query=self.request.GET.get("q", "").strip(),
            selected_school=selected_school,
            selected_department=selected_department,
            result_count=self.object_list.count(),
        )
        return context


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
        faculty_profile = UniversityFaculty.objects.filter(user=self.request.user).first()
        ctx.update(
            page_title="Courses",
            active_nav="courses",
            nav_items=faculty_nav_for(self.request.user),
            faculty_profile=faculty_profile,
            assigned_catalog_courses=(
                faculty_profile.courses_assigned.select_related("department")
                if faculty_profile
                else CourseCatalogEntry.objects.none()
            ),
            assigned_sections=(
                UniversitySection.objects.filter(faculty=faculty_profile)
                .select_related("course", "offered_course", "room")
                .prefetch_related("assigned_students")
                if faculty_profile
                else UniversitySection.objects.none()
            ),
        )
        return ctx


class FacultySectionDetailView(RoleRequiredMixin, DetailView):
    allowed_role = "faculty"
    template_name = "courses/faculty_section_detail.html"
    context_object_name = "section"

    def get_queryset(self):
        return UniversitySection.objects.filter(faculty__user=self.request.user).select_related(
            "course", "offered_course", "room"
        )

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        section = self.object
        students = section.assigned_students.select_related("user", "program").order_by("student_id")
        ctx.update(
            page_title=f"{section.course.course_id} — Section {section.section_no}",
            active_nav="courses",
            nav_items=faculty_nav_for(self.request.user),
            section=section,
            students=students,
        )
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
        ctx.update(page_title="Add Course", active_nav="courses", nav_items=faculty_nav_for(self.request.user))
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
        ctx.update(page_title="Edit Course", active_nav="courses", nav_items=faculty_nav_for(self.request.user))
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
