from django.contrib import admin

from .models import Chunk, DriveFolder, SourceFile


@admin.register(DriveFolder)
class DriveFolderAdmin(admin.ModelAdmin):
    list_display = ("course", "sync_status", "last_synced_at", "last_checked_at")
    list_filter = ("sync_status",)
    readonly_fields = ("created_at", "updated_at")


@admin.register(SourceFile)
class SourceFileAdmin(admin.ModelAdmin):
    list_display = ("name", "folder", "status", "mime_type", "updated_at")
    list_filter = ("status",)
    search_fields = ("name", "external_file_id")
    readonly_fields = ("created_at", "updated_at")


@admin.register(Chunk)
class ChunkAdmin(admin.ModelAdmin):
    list_display = ("source_file", "course", "chunk_index", "is_current")
    list_filter = ("is_current", "course")
    readonly_fields = ("created_at",)
