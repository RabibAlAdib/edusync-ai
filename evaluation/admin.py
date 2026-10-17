from django.contrib import admin

from .models import Evaluation


@admin.register(Evaluation)
class EvaluationAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "student",
        "course",
        "status",
        "ai_suggested_score",
        "final_score",
        "reviewed_by",
        "created_at",
    )
    list_filter = ("status", "course")
