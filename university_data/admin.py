from django.contrib import admin
from django.db.models import Sum, Value
from django.db.models.functions import Coalesce

from .models import (
    FacultyCourseAssignment,
    SectionStudentAssignment,
    StudentCompletedCourse,
    UniversityAcademicCalendarEvent,
    UniversityClassSession,
    UniversityDatasetNote,
    UniversityDepartment,
    UniversityElectivePoolEntry,
    UniversityFaculty,
    UniversityOffering,
    UniversityProgram,
    UniversityProgramPlanEntry,
    UniversityRoom,
    UniversityScheduleTiming,
    UniversitySection,
    UniversityStudent,
    UniversityStudentEnrollment,
)


class FacultyCourseAssignmentInline(admin.TabularInline):
    model = FacultyCourseAssignment
    extra = 0
    autocomplete_fields = ("course",)


class StudentCompletedCourseInline(admin.TabularInline):
    model = StudentCompletedCourse
    extra = 0
    autocomplete_fields = ("course",)


class SectionStudentAssignmentInline(admin.TabularInline):
    model = SectionStudentAssignment
    extra = 0
    autocomplete_fields = ("student",)


@admin.register(UniversityDepartment)
class UniversityDepartmentAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "school")
    list_filter = ("school",)
    search_fields = ("code", "name", "school__title")
    list_select_related = ("school",)


@admin.register(UniversityFaculty)
class UniversityFacultyAdmin(admin.ModelAdmin):
    list_display = ("faculty_id", "name", "department", "school", "designation", "email")
    list_filter = ("school", "department", "designation")
    search_fields = ("faculty_id", "name", "email", "department__code")
    list_select_related = ("user", "school", "department")
    autocomplete_fields = ("user", "school", "department")
    inlines = (FacultyCourseAssignmentInline,)
    list_per_page = 50


@admin.register(UniversityRoom)
class UniversityRoomAdmin(admin.ModelAdmin):
    list_display = ("room_no", "building_no", "floor_no", "room_type", "capacity", "origin")
    list_filter = ("building_no", "floor_no", "room_type", "origin")
    search_fields = ("room_no", "building_no")
    list_per_page = 50


@admin.register(UniversityProgram)
class UniversityProgramAdmin(admin.ModelAdmin):
    list_display = (
        "program_code",
        "name",
        "department",
        "school",
        "student_count",
        "plan_semesters",
        "plan_credits",
    )
    list_filter = ("school", "department")
    search_fields = ("program_code", "name", "department__code")
    list_select_related = ("school", "department")
    autocomplete_fields = ("school", "department")


@admin.register(UniversityStudent)
class UniversityStudentAdmin(admin.ModelAdmin):
    list_display = (
        "student_id",
        "name",
        "department",
        "program",
        "year",
        "completed_credit",
        "calculated_credit",
        "cgpa",
        "user",
    )
    list_filter = ("school", "department", "program", "year", "current_term")
    search_fields = ("student_id", "name", "user__username", "program__program_code")
    list_select_related = ("user", "department", "program", "school", "advisor_faculty")
    autocomplete_fields = ("user", "department", "school", "advisor_faculty", "program")
    readonly_fields = ("calculated_completed_credit",)
    inlines = (StudentCompletedCourseInline,)
    list_per_page = 50
    fieldsets = (
        ("Account and identity", {"fields": ("student_id", "user", "name")}),
        ("School and program", {"fields": ("school", "department", "program", "advisor_faculty")}),
        (
            "Academic progress",
            {
                "fields": (
                    "completed_credit",
                    "calculated_completed_credit",
                    "semester_count",
                    "year",
                    "cgpa",
                    "current_credit",
                    "current_term",
                    "admission_term",
                    "joining_date",
                    "current_semester",
                )
            },
        ),
    )

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(
            _calculated_credit=Coalesce(Sum("completed_courses__credit"), Value(0))
        )

    @admin.display(description="Calculated credits", ordering="_calculated_credit")
    def calculated_credit(self, obj):
        return obj._calculated_credit


@admin.register(UniversityOffering)
class UniversityOfferingAdmin(admin.ModelAdmin):
    list_display = ("offered_course_id", "course", "term", "section_count", "total_enrolled")
    list_filter = ("year", "semester_name", "term")
    search_fields = ("offered_course_id", "course__course_id", "course__course_name", "term")
    list_select_related = ("course",)
    autocomplete_fields = ("course",)
    list_per_page = 50


@admin.register(UniversitySection)
class UniversitySectionAdmin(admin.ModelAdmin):
    list_display = (
        "offered_course",
        "section_no",
        "course_name",
        "faculty",
        "room",
        "student_count",
        "seats_available",
    )
    list_filter = ("course_type", "offered_course__term", "room__building_no")
    search_fields = ("offered_course__offered_course_id", "course__course_id", "course_name")
    list_select_related = ("offered_course", "course", "faculty", "room")
    autocomplete_fields = ("offered_course", "course", "faculty", "room")
    inlines = (SectionStudentAssignmentInline,)
    list_per_page = 50


@admin.register(UniversityScheduleTiming)
class UniversityScheduleTimingAdmin(admin.ModelAdmin):
    list_display = ("offered_course", "section_no", "date", "time", "day", "course", "faculty", "room")
    list_filter = ("date", "day", "slot", "weekdays")
    search_fields = ("offered_course__offered_course_id", "course__course_id", "faculty__name", "room__room_no")
    list_select_related = ("offered_course", "course", "faculty", "room")
    autocomplete_fields = ("offered_course", "course", "faculty", "room")
    list_per_page = 50


@admin.register(UniversityStudentEnrollment)
class UniversityStudentEnrollmentAdmin(admin.ModelAdmin):
    list_display = ("student", "offered_course", "course", "section_no", "day", "slot", "room", "faculty")
    list_filter = ("day", "slot", "offered_course__term", "room__building_no")
    search_fields = ("student__student_id", "student__name", "offered_course__offered_course_id", "course__course_id")
    list_select_related = ("student", "offered_course", "course", "room", "faculty")
    autocomplete_fields = ("student", "offered_course", "course", "room", "faculty")
    list_per_page = 50


@admin.register(UniversityClassSession)
class UniversityClassSessionAdmin(admin.ModelAdmin):
    list_display = (
        "offered_course",
        "section_no",
        "session_no",
        "date",
        "weekday",
        "start_time",
        "room",
        "faculty",
        "status",
    )
    list_filter = ("date", "weekday", "status", "slot", "room__building_no")
    search_fields = ("offered_course__offered_course_id", "faculty__name", "room__room_no")
    list_select_related = ("offered_course", "room", "faculty")
    autocomplete_fields = ("offered_course", "room", "faculty")
    list_per_page = 50


@admin.register(UniversityAcademicCalendarEvent)
class UniversityAcademicCalendarEventAdmin(admin.ModelAdmin):
    list_display = ("event", "start_date", "end_date", "status", "source_row_number")
    list_filter = ("status", "start_date")
    search_fields = ("event", "source_note")


@admin.register(UniversityProgramPlanEntry)
class UniversityProgramPlanEntryAdmin(admin.ModelAdmin):
    list_display = ("program", "semester_no", "course", "slot_type", "credit", "source_row_number")
    list_filter = ("program", "semester_no", "slot_type")
    search_fields = ("program__program_code", "course__course_id", "slot_type")
    list_select_related = ("program", "course")
    autocomplete_fields = ("program", "course")
    list_per_page = 50


@admin.register(UniversityElectivePoolEntry)
class UniversityElectivePoolEntryAdmin(admin.ModelAdmin):
    list_display = ("pool", "course")
    list_filter = ("pool",)
    search_fields = ("pool", "course__course_id", "course__course_name")
    list_select_related = ("course",)
    autocomplete_fields = ("course",)


@admin.register(UniversityDatasetNote)
class UniversityDatasetNoteAdmin(admin.ModelAdmin):
    list_display = ("row_number", "label")
    search_fields = ("label", "value")
    ordering = ("row_number",)
