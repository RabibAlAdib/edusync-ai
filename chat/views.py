"""
chat/views.py — Student Chatbot UI + the SSE streaming endpoint.

Sequence (Chatbot Spec §7's "SSE streamed answers" walkthrough):
1. SendMessageView (POST, CSRF-protected, ordinary form submit) saves the
   student's Message — classified into one of the 4 intents at send time —
   and immediately creates the paired assistant Message row empty
   (is_complete=False). Redirects back to the conversation page.
2. The conversation page detects that pending row and opens a GET
   EventSource to StreamReplyView for it. GET, not POST, because the
   browser's native EventSource API only supports GET — the session cookie
   still authenticates it, and GET needs no CSRF token, so this needed no
   extra JS framework or htmx-sse extension, just plain EventSource.
3. StreamReplyView computes the reply (chat.services.generate_reply,
   dispatched by the student row's intent) and yields it as "chunk" SSE
   events, word by word, then a final "done" event with citations/
   escalation metadata, and persists the completed assistant row.

The word-by-word split is a real demonstration of the same
StreamingHttpResponse/SSE mechanism a real token-by-token LLM stream will
use in Week 6 — only the source of the chunks changes, not the wiring.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator

from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import transaction
from django.db.models import Count
from django.db.models.functions import TruncDate
from django.http import StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import DetailView, TemplateView

from accounts.mixins import RoleRequiredMixin
from accounts.models import AuditLog
from courses.models import Course
from portal.views import STUDENT_NAV, faculty_nav_for

from .forms import SolutionFormatForm
from .forms import FacultyMessageComposeForm, FacultyMessageReplyForm
from .intents import classify_intent
from .models import Conversation, FacultyMessageEntry, FacultyMessageThread, Message
from .services import generate_reply
from .throttling import RateLimitMixin

# Seconds between word-chunks — purely a demo pacing so the stream is
# visibly incremental rather than instant; has no bearing on a real
# provider's own token timing once Week 6 wires one in.
STREAM_WORD_DELAY = 0.04

# Week 7 insights: a student with this many flagged messages in one course
# is surfaced as "struggling" — a simple DB-only count, not a model's
# judgment call, and deliberately conservative (one or two flags is normal
# noise; a run of them is a pattern worth a faculty member's attention).
STRUGGLE_FLAG_THRESHOLD = 3

# How many days of "activity by day" to show — a bar-chart substitute given
# no charting library is wired into this server-rendered stack (see the
# faculty_review.html table it feeds).
ACTIVITY_WINDOW_DAYS = 14


def _sse_event(data: str, *, event: str | None = None) -> str:
    lines = [f"event: {event}"] if event else []
    lines += [f"data: {line}" for line in data.split("\n")]
    return "\n".join(lines) + "\n\n"


class StudentChatHomeView(RoleRequiredMixin, TemplateView):
    """Screen #17 AI Chatbot (landing) — past conversations + start a new one."""

    allowed_role = "student"
    template_name = "chat/student_home.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(
            page_title="AI Chatbot",
            active_nav="chatbot",
            nav_items=STUDENT_NAV,
            conversations=Conversation.objects.filter(student=self.request.user).select_related("course"),
            enrolled_courses=Course.objects.filter(enrollments__student=self.request.user),
        )
        return ctx


class StartConversationView(RoleRequiredMixin, View):
    allowed_role = "student"

    def post(self, request):
        course = get_object_or_404(
            Course, pk=request.POST.get("course_id"), enrollments__student=request.user
        )
        conversation = Conversation.objects.create(student=request.user, course=course)
        return redirect("chat:conversation", pk=conversation.pk)


class ConversationDetailView(RoleRequiredMixin, DetailView):
    allowed_role = "student"
    template_name = "chat/conversation.html"
    context_object_name = "conversation"

    def get_queryset(self):
        # Scoped to request.user, same FR-005-style pattern as every other
        # app — another student's conversation 404s rather than leaking it.
        return Conversation.objects.filter(student=self.request.user).select_related("course")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        # Normally at most one row, but a student can send a second message
        # before the first finishes streaming (e.g. a quick resend) — every
        # still-pending row needs its own SSE connection opened on load, or
        # whichever one isn't first in there never gets a reply at all.
        pending = self.object.messages.filter(sender=Message.Sender.ASSISTANT, is_complete=False)
        ctx.update(
            page_title=f"Chat — {self.object.course.code}",
            active_nav="chatbot",
            nav_items=STUDENT_NAV,
            conversations=Conversation.objects.filter(student=self.request.user).select_related("course"),
            chat_messages=self.object.messages.select_related("replies_to"),
            pending_messages=pending,
        )
        return ctx


class SendMessageView(RateLimitMixin, RoleRequiredMixin, View):
    allowed_role = "student"
    # Real work happens per message (intent classification, and once an
    # LLM key is set, a real generation call) — cap it (Week 11).
    rate_limit_count = 20
    rate_limit_window_seconds = 60

    def post(self, request, pk):
        conversation = get_object_or_404(Conversation, pk=pk, student=request.user)
        text = request.POST.get("content", "").strip()
        attachment = request.FILES.get("attachment")

        if not text and not attachment:
            messages.error(request, "Type a message or attach a file first.")
            return redirect("chat:conversation", pk=conversation.pk)

        intent = classify_intent(text, has_attachment=bool(attachment))
        student_message = Message.objects.create(
            conversation=conversation,
            sender=Message.Sender.STUDENT,
            content=text,
            intent=intent,
            attachment=attachment,
        )
        Message.objects.create(
            conversation=conversation,
            sender=Message.Sender.ASSISTANT,
            content="",
            is_complete=False,
            replies_to=student_message,
        )
        conversation.save()  # bump updated_at for the "recent conversations" ordering
        return redirect("chat:conversation", pk=conversation.pk)


class StreamReplyView(RateLimitMixin, RoleRequiredMixin, View):
    """
    GET-only SSE endpoint — see module docstring for the full sequence.

    The reply is computed and saved up front, in the request itself,
    *before* any streaming starts — not inside the generator. Word-by-word
    SSE emission below is then a pure presentational replay of an already-
    persisted string, so a dropped connection (the student sends another
    message, closes the tab, or just has a slow network) mid-"typing" can
    never leave a Message row stuck empty: the database write already
    happened regardless of how much of the replay the browser saw. An
    earlier version computed-and-saved *inside* the generator, after the
    word loop — a real browser navigation away mid-stream aborted that
    generator before it reached the save, permanently losing the reply.
    Caught by this week's own browser verification, not left in.
    """

    allowed_role = "student"
    # The real conversation flow opens one of these per pending reply —
    # generous headroom over that, still a real cap (Week 11).
    rate_limit_count = 40
    rate_limit_window_seconds = 60

    def get(self, request, pk):
        assistant_message = get_object_or_404(
            Message.objects.select_related("conversation", "conversation__course", "replies_to"),
            pk=pk,
            sender=Message.Sender.ASSISTANT,
            conversation__student=request.user,
        )

        if not assistant_message.is_complete:
            student_message = assistant_message.replies_to
            reply = generate_reply(student_message=student_message)
            assistant_message.content = reply["content"]
            assistant_message.citations = reply["citations"]
            assistant_message.needs_faculty_attention = reply["needs_faculty_attention"]
            assistant_message.is_complete = True
            assistant_message.save()

            if reply["needs_faculty_attention"] and not student_message.needs_faculty_attention:
                student_message.needs_faculty_attention = True
                student_message.save(update_fields=["needs_faculty_attention"])

        # From here on `assistant_message` holds the final, saved content —
        # whether just computed above or already complete from an earlier
        # request (a reconnect/page-refresh replays the same saved string).
        content = assistant_message.content
        citations = assistant_message.citations
        needs_faculty_attention = assistant_message.needs_faculty_attention

        def stream() -> Iterator[str]:
            words = content.split(" ")
            for i, word in enumerate(words):
                chunk = word + (" " if i < len(words) - 1 else "")
                yield _sse_event(chunk, event="chunk")
                time.sleep(STREAM_WORD_DELAY)
            yield _sse_event(
                json.dumps({"citations": citations, "needs_faculty_attention": needs_faculty_attention}),
                event="done",
            )

        response = StreamingHttpResponse(stream(), content_type="text/event-stream")
        response["Cache-Control"] = "no-cache"
        response["X-Accel-Buffering"] = "no"  # disable reverse-proxy buffering in prod (NFR: real streaming)
        return response


class StudentMessageInboxView(RoleRequiredMixin, TemplateView):
    allowed_role = "student"
    template_name = "chat/direct_message_list.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx.update(
            page_title="Messages to Faculty",
            active_nav="messages",
            nav_items=STUDENT_NAV,
            threads=FacultyMessageThread.objects.filter(student=self.request.user).select_related(
                "faculty"
            ),
            compose_form=FacultyMessageComposeForm(),
            is_faculty_inbox=False,
        )
        return ctx


class FacultyMessageInboxView(RoleRequiredMixin, TemplateView):
    allowed_role = "faculty"
    template_name = "chat/direct_message_list.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        from portal.views import faculty_nav_for

        ctx.update(
            page_title="Student Messages",
            active_nav="messages",
            nav_items=faculty_nav_for(self.request.user),
            threads=FacultyMessageThread.objects.filter(faculty=self.request.user).select_related(
                "student"
            ),
            is_faculty_inbox=True,
        )
        return ctx


class StudentMessageCreateView(RoleRequiredMixin, View):
    allowed_role = "student"
    template_name = "chat/direct_message_compose.html"

    def get(self, request):
        from portal.views import STUDENT_NAV

        return render(
            request,
            self.template_name,
            {
                "page_title": "Contact Faculty",
                "active_nav": "messages",
                "nav_items": STUDENT_NAV,
                "form": FacultyMessageComposeForm(),
            },
        )

    def post(self, request):
        form = FacultyMessageComposeForm(request.POST)
        if not form.is_valid():
            from portal.views import STUDENT_NAV

            return render(
                request,
                self.template_name,
                {
                    "page_title": "Contact Faculty",
                    "active_nav": "messages",
                    "nav_items": STUDENT_NAV,
                    "form": form,
                },
            )
        with transaction.atomic():
            thread = FacultyMessageThread.objects.create(
                student=request.user,
                faculty=form.cleaned_data["faculty"],
                subject=form.cleaned_data["subject"],
            )
            FacultyMessageEntry.objects.create(
                thread=thread, sender=request.user, content=form.cleaned_data["content"]
            )
            from notifications.models import Notification

            Notification.objects.create(
                recipient=thread.faculty,
                category=Notification.Category.STUDENT_MESSAGE,
                message=f"New student message from {request.user.get_full_name() or request.user.username}: "
                f"{thread.subject}",
                link=reverse("direct_messages:faculty_thread", args=[thread.pk]),
            )
        messages.success(request, "Your message was sent to the faculty member.")
        return redirect("direct_messages:student_thread", pk=thread.pk)


class FacultyMessageThreadView(LoginRequiredMixin, DetailView):
    model = FacultyMessageThread
    template_name = "chat/direct_message_thread.html"
    context_object_name = "thread"
    login_url = "/accounts/login/"

    def get_queryset(self):
        if self.request.user.role == "student":
            return FacultyMessageThread.objects.filter(student=self.request.user).select_related(
                "student", "faculty"
            )
        if self.request.user.role == "faculty":
            return FacultyMessageThread.objects.filter(faculty=self.request.user).select_related(
                "student", "faculty"
            )
        return FacultyMessageThread.objects.none()

    def get(self, request, *args, **kwargs):
        response = super().get(request, *args, **kwargs)
        self.object.messages.filter(read_at__isnull=True).exclude(sender=request.user).update(
            read_at=timezone.now()
        )
        from notifications.models import Notification

        link = request.path
        Notification.objects.filter(recipient=request.user, link=link, read=False).update(read=True)
        return response

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        form = FacultyMessageReplyForm(request.POST)
        if form.is_valid():
            with transaction.atomic():
                entry = form.save(commit=False)
                entry.thread = self.object
                entry.sender = request.user
                entry.save()
                self.object.save(update_fields=["updated_at"])
                recipient = (
                    self.object.faculty
                    if request.user == self.object.student
                    else self.object.student
                )
                category = (
                    "student_message"
                    if request.user == self.object.student
                    else "faculty_reply"
                )
                link_name = (
                    "direct_messages:faculty_thread"
                    if recipient.role == "faculty"
                    else "direct_messages:student_thread"
                )
                from notifications.models import Notification

                Notification.objects.create(
                    recipient=recipient,
                    category=category,
                    message=f"New message in “{self.object.subject}” from "
                    f"{request.user.get_full_name() or request.user.username}.",
                    link=reverse(link_name, args=[self.object.pk]),
                )
            messages.success(request, "Message sent.")
            if request.user.role == "faculty":
                return redirect("direct_messages:faculty_thread", pk=self.object.pk)
            return redirect("direct_messages:student_thread", pk=self.object.pk)
        return self.render_to_response(self.get_context_data(form=form))

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        from portal.views import STUDENT_NAV, faculty_nav_for

        is_faculty = self.request.user.role == "faculty"
        ctx.update(
            page_title=self.object.subject,
            active_nav="messages",
            nav_items=faculty_nav_for(self.request.user) if is_faculty else STUDENT_NAV,
            thread_messages=self.object.messages.select_related("sender"),
            reply_form=kwargs.get("form") or FacultyMessageReplyForm(),
            other_party=self.object.student if is_faculty else self.object.faculty,
        )
        return ctx


# --- Week 6: Solution-Format upload (Faculty) -------------------------------


class FacultySolutionFormatListView(RoleRequiredMixin, TemplateView):
    """Screen: Faculty — Solution-Format Upload. Per-course, like Sources:
    Drive Training — a solved-example format is a per-course concept."""

    allowed_role = "faculty"
    template_name = "chat/faculty_solution_formats.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        course = get_object_or_404(Course, pk=self.kwargs["course_pk"], owner=self.request.user)
        ctx.update(
            page_title=f"Solution Formats — {course.code}",
            active_nav="solution_formats",
            nav_items=faculty_nav_for(self.request.user),
            course=course,
            formats=course.solution_formats.select_related("uploaded_by"),
            form=SolutionFormatForm(),
        )
        return ctx


class FacultySolutionFormatUploadView(RoleRequiredMixin, View):
    allowed_role = "faculty"

    def post(self, request, course_pk):
        course = get_object_or_404(Course, pk=course_pk, owner=request.user)
        form = SolutionFormatForm(request.POST, request.FILES)
        if form.is_valid():
            solution_format = form.save(commit=False)
            solution_format.course = course
            solution_format.uploaded_by = request.user
            solution_format.save()
            messages.success(request, f'"{solution_format.title}" uploaded.')
        else:
            messages.error(request, "Couldn't save that — check the title and image fields.")
        return redirect("chat_faculty:faculty_solution_formats", course_pk=course.pk)


# --- Week 6: Faculty chat review (privacy-by-default) -----------------------


class FacultyChatReviewView(RoleRequiredMixin, TemplateView):
    """
    Screen: Faculty — Insights (chat review half; Chatbot Spec §6, Custom
    Instruction.md rule #4 — "privacy by default: faculty see topic-level
    analytics; identified chats only with student opt-in or a flag rule").

    Every student message already carries `needs_faculty_attention` — set
    on an explicit escalation or whenever a path's real backend isn't
    configured yet (both are the "flag rule" this design rule names).
    Those conversations are listed here identified, by name, because the
    flag is itself the opt-in. Everything else surfaces only as an
    aggregated intent count — never a per-student transcript — so a
    faculty member cannot casually browse a student's private questions
    unless that student (or the system, on their behalf) actually flagged
    something.
    """

    allowed_role = "faculty"
    template_name = "chat/faculty_review.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        courses = Course.objects.filter(owner=self.request.user)
        escalated = (
            Conversation.objects.filter(course__in=courses, messages__needs_faculty_attention=True)
            .select_related("student", "course")
            .distinct()
        )
        intent_breakdown = (
            Message.objects.filter(
                conversation__course__in=courses, sender=Message.Sender.STUDENT
            )
            .values("intent")
            .annotate(count=Count("id"))
            .order_by("-count")
        )

        # Struggle flag: students with STRUGGLE_FLAG_THRESHOLD+ flagged
        # messages in one course — a count, not a diagnosis (see module
        # docstring's privacy-by-default rationale; a name appears here
        # only because the flags themselves are each an opt-in/system flag,
        # same basis as the escalated-conversations list above).
        struggling_students = (
            Message.objects.filter(
                conversation__course__in=courses,
                sender=Message.Sender.STUDENT,
                needs_faculty_attention=True,
            )
            .values("conversation__student__id", "conversation__student__username",
                     "conversation__student__first_name", "conversation__student__last_name",
                     "conversation__course__code")
            .annotate(flag_count=Count("id"))
            .filter(flag_count__gte=STRUGGLE_FLAG_THRESHOLD)
            .order_by("-flag_count")
        )

        # Repeated questions: exact-text frequency, not semantic FAQ
        # clustering (that needs an LLM/embeddings, out of scope without a
        # real key) — still a genuinely useful, honestly-labeled proxy.
        repeated_questions = (
            Message.objects.filter(
                conversation__course__in=courses, sender=Message.Sender.STUDENT
            )
            .exclude(content="")
            .values("content")
            .annotate(count=Count("id"))
            .filter(count__gte=2)
            .order_by("-count")[:10]
        )

        # Activity by day: a day-bucketed message count table, standing in
        # for a heatmap chart (no charting library in this stack).
        since = timezone.now() - timedelta(days=ACTIVITY_WINDOW_DAYS)
        activity_by_day = (
            Message.objects.filter(
                conversation__course__in=courses,
                sender=Message.Sender.STUDENT,
                created_at__gte=since,
            )
            .annotate(day=TruncDate("created_at"))
            .values("day")
            .annotate(count=Count("id"))
            .order_by("-day")
        )

        ctx.update(
            page_title="Chat Review & Insights",
            active_nav="insights",
            nav_items=faculty_nav_for(self.request.user),
            courses=courses,
            escalated_conversations=escalated,
            intent_breakdown=intent_breakdown,
            struggling_students=struggling_students,
            repeated_questions=repeated_questions,
            activity_by_day=activity_by_day,
            struggle_flag_threshold=STRUGGLE_FLAG_THRESHOLD,
            activity_window_days=ACTIVITY_WINDOW_DAYS,
        )
        return ctx


class FacultyConversationDetailView(RoleRequiredMixin, DetailView):
    """
    Read-only full-transcript view of ONE conversation — reachable only
    for a conversation that has actually been flagged
    (needs_faculty_attention=True on some message), enforced at the
    queryset level, not just hidden in the UI. Viewing writes an AuditLog
    entry: "every identified-chat view... is written here" is literally
    what accounts.models.AuditLog's own docstring already promised.
    """

    allowed_role = "faculty"
    template_name = "chat/faculty_conversation_detail.html"
    context_object_name = "conversation"

    def get_queryset(self):
        courses = Course.objects.filter(owner=self.request.user)
        return (
            Conversation.objects.filter(course__in=courses, messages__needs_faculty_attention=True)
            .select_related("student", "course")
            .distinct()
        )

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        student_label = self.object.student.get_full_name() or self.object.student.username
        ctx.update(
            page_title=f"Conversation — {student_label}",
            active_nav="insights",
            nav_items=faculty_nav_for(self.request.user),
            chat_messages=self.object.messages.select_related("replies_to"),
        )
        return ctx

    def get(self, request, *args, **kwargs):
        response = super().get(request, *args, **kwargs)
        AuditLog.objects.create(
            actor=request.user,
            action="chat_identified_view",
            target_type="Conversation",
            target_id=str(self.object.pk),
            detail={"student": self.object.student.username, "course": self.object.course.code},
        )
        return response
