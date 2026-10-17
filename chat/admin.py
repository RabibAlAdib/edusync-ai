from django.contrib import admin

from .models import Conversation, Message, SolutionFormat


class MessageInline(admin.TabularInline):
    model = Message
    fk_name = "conversation"
    extra = 0
    fields = ("sender", "intent", "content", "needs_faculty_attention", "is_complete", "created_at")
    readonly_fields = ("created_at",)


@admin.register(Conversation)
class ConversationAdmin(admin.ModelAdmin):
    list_display = ("id", "student", "course", "created_at", "updated_at")
    list_filter = ("course",)
    inlines = [MessageInline]


@admin.register(Message)
class MessageAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "conversation",
        "sender",
        "intent",
        "needs_faculty_attention",
        "is_complete",
        "created_at",
    )
    list_filter = ("sender", "intent", "needs_faculty_attention", "is_complete")


@admin.register(SolutionFormat)
class SolutionFormatAdmin(admin.ModelAdmin):
    list_display = ("title", "course", "uploaded_by", "created_at")
    list_filter = ("course",)
