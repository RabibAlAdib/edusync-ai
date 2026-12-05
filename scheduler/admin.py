from django.contrib import admin

from .models import (
    BlackoutPeriod,
    Building,
    ConflictReport,
    ExamConstraint,
    Floor,
    HistoricalDataset,
    PublishedSchedule,
    Room,
    RoomRequest,
    SchedulingAgentAssignment,
    TimeSlot,
)


@admin.register(Building)
class BuildingAdmin(admin.ModelAdmin):
    list_display = ("code", "name")


@admin.register(Floor)
class FloorAdmin(admin.ModelAdmin):
    list_display = ("building", "floor_number")
    list_filter = ("building",)


@admin.register(Room)
class RoomAdmin(admin.ModelAdmin):
    list_display = ("room_number", "floor", "capacity", "room_type", "department_affinity", "status")
    list_filter = ("floor__building", "room_type", "status")
    search_fields = ("room_number",)


@admin.register(TimeSlot)
class TimeSlotAdmin(admin.ModelAdmin):
    list_display = ("exam_period", "slot_index", "date", "start_time", "end_time")
    list_filter = ("exam_period",)


@admin.register(BlackoutPeriod)
class BlackoutPeriodAdmin(admin.ModelAdmin):
    list_display = ("exam_period", "date", "time_slot", "reason")
    list_filter = ("exam_period",)


@admin.register(ExamConstraint)
class ExamConstraintAdmin(admin.ModelAdmin):
    list_display = ("course_code", "submitted_by", "status", "exam_period", "created_at")
    list_filter = ("status", "exam_period")


@admin.register(SchedulingAgentAssignment)
class SchedulingAgentAssignmentAdmin(admin.ModelAdmin):
    list_display = ("agent", "department", "faculty", "active", "assigned_at")
    list_filter = ("active", "department")


@admin.register(PublishedSchedule)
class PublishedScheduleAdmin(admin.ModelAdmin):
    list_display = ("course_code", "room", "time_slot", "is_locked", "published_at")
    list_filter = ("is_locked",)


@admin.register(RoomRequest)
class RoomRequestAdmin(admin.ModelAdmin):
    list_display = ("faculty", "course_code", "request_type", "room", "requested_date", "status")
    list_filter = ("request_type", "status", "requested_date")
    search_fields = ("faculty__username",)
    list_editable = ("status",)


@admin.register(HistoricalDataset)
class HistoricalDatasetAdmin(admin.ModelAdmin):
    list_display = ("exam_period", "file", "uploaded_by", "uploaded_at", "parsed")
    list_filter = ("parsed",)


@admin.register(ConflictReport)
class ConflictReportAdmin(admin.ModelAdmin):
    list_display = ("run_id", "course_a_code", "course_b_code", "reason", "resolved")
    list_filter = ("resolved", "run_id")
