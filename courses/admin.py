from django.contrib import admin

from .models import (
    Course,
    CourseCatalogEntry,
    CourseDepartment,
    CourseSchool,
    Enrollment,
)


@admin.register(CourseSchool)
class CourseSchoolAdmin(admin.ModelAdmin):
    list_display = ("title",)
    search_fields = ("title",)


@admin.register(CourseDepartment)
class CourseDepartmentAdmin(admin.ModelAdmin):
    list_display = ("code", "school")
    list_filter = ("school",)
    search_fields = ("code", "school__title")
    list_select_related = ("school",)


@admin.register(CourseCatalogEntry)
class CourseCatalogEntryAdmin(admin.ModelAdmin):
    list_display = (
        "course_id",
        "course_name",
        "school_title",
        "department",
        "credit_hour",
        "credit",
    )
    list_filter = ("department__school", "department")
    search_fields = (
        "course_id",
        "course_name",
        "cooffered_with",
        "prerequisite_course",
        "department__code",
        "department__school__title",
    )
    list_select_related = ("department", "department__school")
    list_per_page = 50

    @admin.display(description="School", ordering="department__school__title")
    def school_title(self, obj):
        return obj.department.school.title


@admin.register(Course)
class CourseAdmin(admin.ModelAdmin):
    list_display = ("code", "title", "department", "owner", "is_student_visible", "release_date")
    list_filter = ("department", "is_student_visible")
    search_fields = ("code", "title")


@admin.register(Enrollment)
class EnrollmentAdmin(admin.ModelAdmin):
    list_display = ("student", "course", "enrolled_at")
    list_filter = ("course",)
    search_fields = ("student__username", "course__code")
