from django.conf import settings
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt
from django.views.generic import DetailView
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.mixins import RoleRequiredMixin
from courses.models import Course
from portal.views import faculty_nav_for

from .models import DriveFolder
from .services import sync_course_folder
from .tasks import sync_course_folder_task

# ---------------------------------------------------------------------
# Faculty — Sources: Drive Training. Per-course, since a Drive folder is
# a per-course concept (FR-006); reached from a "Sources" link on each
# row of the Faculty course list (courses:faculty_list).
# ---------------------------------------------------------------------


class FacultySourcesView(RoleRequiredMixin, DetailView):
    allowed_role = "faculty"
    template_name = "ingestion/faculty_sources.html"
    context_object_name = "course"

    def get_queryset(self):
        # FR-005, same ownership scoping as courses/views.py: another
        # Faculty member's course 404s rather than leaking its Sources page.
        return Course.objects.filter(owner=self.request.user)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        folder = DriveFolder.objects.filter(course=self.object).first()
        ctx.update(
            page_title=f"Sources — {self.object.code}",
            active_nav="sources",
            nav_items=faculty_nav_for(self.request.user),
            folder=folder,
            source_files=folder.source_files.all() if folder else [],
        )
        return ctx


class FacultySyncNowView(RoleRequiredMixin, View):
    allowed_role = "faculty"

    def post(self, request, pk):
        course = get_object_or_404(Course, pk=pk, owner=request.user)
        if not course.drive_folder_link:
            messages.error(request, "Set a Drive folder link on this course before syncing.")
        else:
            result = sync_course_folder(course)
            if result.error:
                messages.error(request, f"Sync failed: {result.error}")
            else:
                messages.success(
                    request,
                    f"Sync complete — {result.new} new, {result.changed} changed, "
                    f"{result.retried} retried, {result.unchanged} unchanged, "
                    f"{result.failed} failed.",
                )
        return redirect(reverse("ingestion:faculty_sources", args=[pk]))


# ---------------------------------------------------------------------
# Drive push-notification receiver (the "push" half of "push
# notifications plus scheduled polling as the reliable fallback").
# Not session-authenticated — Drive itself calls this — so it checks a
# shared secret instead (DRIVE_WEBHOOK_TOKEN) and is unreachable until
# that's set, matching every other not-yet-configured piece of Week 4.
# ---------------------------------------------------------------------


@method_decorator(csrf_exempt, name="dispatch")
class DriveWebhookView(APIView):
    """
    External callers (the real Drive push-notification service) have no
    Django CSRF cookie to send, so this is exempt like any genuine webhook
    receiver — `DRIVE_WEBHOOK_TOKEN` is the actual authentication, not the
    session/CSRF machinery the rest of the app uses.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        token = request.headers.get("X-Goog-Channel-Token") or request.data.get("token", "")
        if not settings.DRIVE_WEBHOOK_TOKEN or token != settings.DRIVE_WEBHOOK_TOKEN:
            return Response({"detail": "invalid or missing webhook token"}, status=403)

        channel_id = request.headers.get("X-Goog-Channel-Id") or request.data.get("channel_id")
        course_id = request.data.get("course_id")
        folder = None
        if course_id:
            folder = DriveFolder.objects.filter(course_id=course_id).first()
        elif channel_id:
            folder = DriveFolder.objects.filter(webhook_channel_id=channel_id).first()

        if folder is None:
            return Response({"detail": "no matching Drive folder for this notification"}, status=404)

        sync_course_folder_task.delay(folder.course_id)
        return Response({"detail": "sync queued"}, status=202)
