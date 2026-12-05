"""
Chat app tests (Week 5 + Week 6).

Exercised against the real llm.services stub — generate_text/analyze_image
really do raise LLMNotConfiguredError today, so these tests assert the
honest fallback behavior that produces, not a mocked-out success path.
That's the one boundary these tests don't fake past, same reasoning as
ingestion/tests.py's docstring gives for its own LLM-adjacent tests.

Week 6 adds real RAG retrieval (chat.rag, backed by pgvector) and the
Solution-Format + Faculty Chat Review screens. Retrieval tests mock only
`generate_embedding` (the one real external call retrieval depends on) so
the actual cosine-distance query runs for real against real Chunk rows —
same "mock the LLM boundary, not the logic" principle as the rest of the
suite.
"""

from __future__ import annotations

import io
import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from PIL import Image

from accounts.models import AuditLog, Department
from courses.models import Course, Enrollment
from ingestion.models import Chunk, DriveFolder, SourceFile
from llm.services import EmbeddingResult

from .intents import Intent, classify_intent
from .models import (
    Conversation,
    FacultyMessageEntry,
    FacultyMessageThread,
    Message,
    SolutionFormat,
)
from .rag import MAX_RELEVANT_DISTANCE, RetrievedChunk, retrieve_relevant_chunks
from .services import generate_reply, handle_rag, handle_structured_data
from .views import SendMessageView


def _vector(hot_index: int, dims: int = 1536) -> list[float]:
    """A one-hot embedding — two different indices are orthogonal
    (cosine distance 1.0), so tests can place a query exactly on top of
    one chunk's embedding and exactly orthogonal to another's."""
    vec = [0.0] * dims
    vec[hot_index] = 1.0
    return vec


def _tiny_png() -> SimpleUploadedFile:
    """A real, Pillow-valid 1x1 PNG — SolutionFormat.image is an
    ImageField, which validates actual image content on save, unlike
    Message.attachment's plain FileField elsewhere in this suite."""
    buf = io.BytesIO()
    Image.new("RGB", (1, 1), color="white").save(buf, format="PNG")
    buf.seek(0)
    return SimpleUploadedFile("solution.png", buf.read(), content_type="image/png")

User = get_user_model()


def _reconstruct_chunks(sse_body: str) -> str:
    """Join every `chunk` event's data line back into the streamed text."""
    events = sse_body.split("\n\n")
    out = []
    for event in events:
        lines = event.splitlines()
        if lines and lines[0] == "event: chunk":
            out.append("".join(line[len("data: "):] for line in lines[1:]))
    return "".join(out)


class ClassifyIntentTests(TestCase):
    def test_attachment_always_wins(self):
        self.assertEqual(
            classify_intent("what room is the exam in", has_attachment=True), Intent.HOMEWORK_EVAL
        )

    def test_escalation_phrase_detected(self):
        self.assertEqual(
            classify_intent("Can you ask faculty about this?", has_attachment=False), Intent.ESCALATION
        )

    def test_escalation_wins_over_structured_data_keyword(self):
        # Contains "exam room" (a structured-data keyword) AND "ask faculty"
        # (an escalation phrase) — escalation should win.
        self.assertEqual(
            classify_intent("ask faculty what room the exam is in", has_attachment=False),
            Intent.ESCALATION,
        )

    def test_structured_data_keyword_detected(self):
        self.assertEqual(
            classify_intent("what room is the exam in?", has_attachment=False), Intent.STRUCTURED_DATA
        )
        self.assertEqual(
            classify_intent("What's on the syllabus?", has_attachment=False), Intent.STRUCTURED_DATA
        )

    def test_plain_question_defaults_to_rag(self):
        self.assertEqual(
            classify_intent("Can you explain binary search trees?", has_attachment=False), Intent.RAG
        )

    def test_solution_format_phrase_routes_to_structured_data(self):
        self.assertEqual(
            classify_intent("what's the answer format for this exam?", has_attachment=False),
            Intent.STRUCTURED_DATA,
        )
        self.assertEqual(
            classify_intent("can I see a solved example?", has_attachment=False),
            Intent.STRUCTURED_DATA,
        )


class ChatTestBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        dept = Department.objects.create(code="CSE", name="Computer Science & Engineering")
        cls.faculty = User.objects.create_user(
            username="fac1", password="pw", role="faculty", department=dept, first_name="Nabila"
        )
        cls.student = User.objects.create_user(
            username="stu1", password="pw", role="student", department=dept
        )
        cls.other_student = User.objects.create_user(
            username="stu2", password="pw", role="student", department=dept
        )
        cls.course = Course.objects.create(
            department=dept, owner=cls.faculty, title="Data Structures", code="CSE221",
            is_student_visible=True,
        )
        Enrollment.objects.create(student=cls.student, course=cls.course)

    def _make_chunk(self, *, text: str, embedding: list[float] | None, course=None, is_current=True):
        course = course or self.course
        folder, _ = DriveFolder.objects.get_or_create(course=course)
        source_file = SourceFile.objects.create(
            folder=folder, external_file_id=f"f-{SourceFile.objects.count()}", name="notes.txt"
        )
        return Chunk.objects.create(
            source_file=source_file, course=course, chunk_index=0, text=text,
            embedding=embedding, is_current=is_current,
        )


class GenerateReplyTests(ChatTestBase):
    """chat.services.generate_reply — each of the 4 intent-path handlers."""

    def _conversation(self):
        return Conversation.objects.create(student=self.student, course=self.course)

    def test_structured_data_path_is_real_and_honest(self):
        conv = self._conversation()
        msg = Message.objects.create(
            conversation=conv, sender=Message.Sender.STUDENT,
            content="what room is the exam in?", intent=Intent.STRUCTURED_DATA,
        )
        reply = generate_reply(student_message=msg)
        self.assertIn("Routine & Exam Conflict Resolver", reply["content"])
        self.assertFalse(reply["needs_faculty_attention"])

    def test_rag_path_without_llm_key_is_honest_not_fabricated(self):
        conv = self._conversation()
        msg = Message.objects.create(
            conversation=conv, sender=Message.Sender.STUDENT,
            content="Explain binary search trees", intent=Intent.RAG,
        )
        reply = generate_reply(student_message=msg)
        self.assertIn("can't generate a real answer yet", reply["content"])
        self.assertEqual(reply["citations"], [])

    def test_homework_eval_without_attachment(self):
        conv = self._conversation()
        msg = Message.objects.create(
            conversation=conv, sender=Message.Sender.STUDENT,
            content="", intent=Intent.HOMEWORK_EVAL,
        )
        reply = generate_reply(student_message=msg)
        self.assertIn("didn't receive a file", reply["content"])

    def test_homework_eval_with_attachment_without_llm_key_flags_for_faculty(self):
        conv = self._conversation()
        upload = SimpleUploadedFile("hw.png", b"fake-image-bytes", content_type="image/png")
        msg = Message.objects.create(
            conversation=conv, sender=Message.Sender.STUDENT,
            content="", intent=Intent.HOMEWORK_EVAL, attachment=upload,
        )
        reply = generate_reply(student_message=msg)
        self.assertIn("isn't connected on this server yet", reply["content"])
        self.assertTrue(reply["needs_faculty_attention"])

    def test_escalation_path_flags_and_writes_audit_log(self):
        conv = self._conversation()
        msg = Message.objects.create(
            conversation=conv, sender=Message.Sender.STUDENT,
            content="ask faculty please", intent=Intent.ESCALATION,
        )
        reply = generate_reply(student_message=msg)
        self.assertTrue(reply["needs_faculty_attention"])
        self.assertIn("Nabila", reply["content"])
        entry = AuditLog.objects.get(action="chat_escalated")
        self.assertEqual(entry.actor, self.student)
        self.assertEqual(entry.detail["message_id"], msg.pk)


@patch("chat.views.STREAM_WORD_DELAY", 0)
class ChatViewTests(ChatTestBase):
    def test_anonymous_redirected_to_login(self):
        resp = self.client.get("/student/chat/")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/accounts/login/", resp.url)

    def test_non_student_role_forbidden(self):
        self.client.force_login(self.faculty)
        resp = self.client.get("/student/chat/")
        self.assertEqual(resp.status_code, 403)

    def test_home_lists_enrolled_courses_for_starting_a_conversation(self):
        self.client.force_login(self.student)
        resp = self.client.get("/student/chat/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "CSE221")

    def test_start_conversation_requires_enrollment(self):
        other_course = Course.objects.create(
            department=self.course.department, owner=self.faculty, title="OS", code="CSE311",
            is_student_visible=True,
        )
        self.client.force_login(self.student)
        resp = self.client.post("/student/chat/start/", {"course_id": other_course.pk})
        self.assertEqual(resp.status_code, 404)
        self.assertFalse(Conversation.objects.filter(course=other_course).exists())

    def test_start_conversation_for_enrolled_course(self):
        self.client.force_login(self.student)
        resp = self.client.post("/student/chat/start/", {"course_id": self.course.pk})
        conv = Conversation.objects.get(student=self.student, course=self.course)
        self.assertRedirects(resp, f"/student/chat/{conv.pk}/")

    def test_another_students_conversation_404s(self):
        conv = Conversation.objects.create(student=self.other_student, course=self.course)
        self.client.force_login(self.student)
        resp = self.client.get(f"/student/chat/{conv.pk}/")
        self.assertEqual(resp.status_code, 404)

    def test_send_message_creates_paired_student_and_pending_assistant_rows(self):
        conv = Conversation.objects.create(student=self.student, course=self.course)
        self.client.force_login(self.student)
        resp = self.client.post(f"/student/chat/{conv.pk}/send/", {"content": "What is a hash map?"})
        self.assertRedirects(resp, f"/student/chat/{conv.pk}/")

        student_msg = conv.messages.get(sender=Message.Sender.STUDENT)
        assistant_msg = conv.messages.get(sender=Message.Sender.ASSISTANT)
        self.assertEqual(student_msg.intent, Intent.RAG)
        self.assertFalse(assistant_msg.is_complete)
        self.assertEqual(assistant_msg.replies_to_id, student_msg.pk)

    def test_send_message_rejects_empty_submission(self):
        conv = Conversation.objects.create(student=self.student, course=self.course)
        self.client.force_login(self.student)
        resp = self.client.post(f"/student/chat/{conv.pk}/send/", {"content": ""})
        self.assertRedirects(resp, f"/student/chat/{conv.pk}/")
        self.assertEqual(conv.messages.count(), 0)

    def test_stream_view_completes_the_pending_assistant_message(self):
        conv = Conversation.objects.create(student=self.student, course=self.course)
        self.client.force_login(self.student)
        self.client.post(f"/student/chat/{conv.pk}/send/", {"content": "ask faculty for help"})
        assistant_msg = conv.messages.get(sender=Message.Sender.ASSISTANT)

        resp = self.client.get(f"/student/chat/stream/{assistant_msg.pk}/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "text/event-stream")
        body = b"".join(resp.streaming_content).decode()
        self.assertIn("event: chunk", body)
        self.assertIn("event: done", body)

        assistant_msg.refresh_from_db()
        self.assertTrue(assistant_msg.is_complete)
        self.assertTrue(assistant_msg.needs_faculty_attention)
        self.assertIn("flagged this conversation", assistant_msg.content)

        done_line = [ln for ln in body.splitlines() if ln.startswith("data: {")][0]
        payload = json.loads(done_line[len("data: "):])
        self.assertTrue(payload["needs_faculty_attention"])

    def test_stream_view_reconnect_replays_without_recomputing(self):
        conv = Conversation.objects.create(student=self.student, course=self.course)
        self.client.force_login(self.student)
        self.client.post(f"/student/chat/{conv.pk}/send/", {"content": "hello there"})
        assistant_msg = conv.messages.get(sender=Message.Sender.ASSISTANT)

        # First connection streams and completes it.
        first_body = b"".join(
            self.client.get(f"/student/chat/stream/{assistant_msg.pk}/").streaming_content
        ).decode()
        assistant_msg.refresh_from_db()
        saved_content = assistant_msg.content
        self.assertEqual(_reconstruct_chunks(first_body), saved_content)

        # Second connection (simulating a page refresh) replays the exact
        # same saved content rather than recomputing/re-saving it.
        resp = self.client.get(f"/student/chat/stream/{assistant_msg.pk}/")
        second_body = b"".join(resp.streaming_content).decode()
        self.assertEqual(_reconstruct_chunks(second_body), saved_content)

    def test_stream_already_persists_before_any_byte_is_sent_to_the_client(self):
        """
        Regression test for a real bug this week's browser walkthrough
        caught: an earlier version computed+saved the reply *inside* the
        word-streaming loop, after the last chunk — so a client that
        disconnected mid-stream (e.g. the student sent the next message
        before this one finished "typing") aborted the generator before
        the save ever ran, permanently leaving the row empty. The fix
        computes and saves synchronously before the generator is even
        created, so the DB state right after the request starts is already
        final — this asserts that directly, without needing to simulate a
        dropped connection.
        """
        conv = Conversation.objects.create(student=self.student, course=self.course)
        self.client.force_login(self.student)
        self.client.post(f"/student/chat/{conv.pk}/send/", {"content": "hello there"})
        assistant_msg = conv.messages.get(sender=Message.Sender.ASSISTANT)

        response = self.client.get(f"/student/chat/stream/{assistant_msg.pk}/")
        # Before consuming a single byte of response.streaming_content,
        # the row must already be complete and non-empty in the database.
        assistant_msg.refresh_from_db()
        self.assertTrue(assistant_msg.is_complete)
        self.assertNotEqual(assistant_msg.content, "")
        # Draining the stream (as the real client eventually would) must
        # not change what's already saved.
        b"".join(response.streaming_content)
        assistant_msg.refresh_from_db()
        self.assertTrue(assistant_msg.is_complete)

    def test_stream_view_rejects_another_students_message(self):
        conv = Conversation.objects.create(student=self.other_student, course=self.course)
        msg = Message.objects.create(
            conversation=conv, sender=Message.Sender.STUDENT, content="hi", intent=Intent.RAG
        )
        assistant_msg = Message.objects.create(
            conversation=conv, sender=Message.Sender.ASSISTANT, content="",
            is_complete=False, replies_to=msg,
        )
        self.client.force_login(self.student)
        resp = self.client.get(f"/student/chat/stream/{assistant_msg.pk}/")
        self.assertEqual(resp.status_code, 404)


class RateLimitAndUploadValidationTests(ChatTestBase):
    """Week 11 security pass: chat.throttling.RateLimitMixin (applied to
    SendMessageView/StreamReplyView) and accounts.validators (applied to
    Message.attachment/SolutionFormat.image). Clears the real shared cache
    before/after — these hit config/settings/base.py's actual Redis-backed
    CACHES["default"], not a per-test in-memory stand-in, so a stale
    counter from an earlier test run must never leak in or out."""

    def setUp(self):
        from django.core.cache import cache

        cache.clear()

    def tearDown(self):
        from django.core.cache import cache

        cache.clear()

    def test_send_message_throttled_after_too_many_requests(self):
        conversation = Conversation.objects.create(student=self.student, course=self.course)
        self.client.force_login(self.student)
        limit = SendMessageView.rate_limit_count
        for _ in range(limit):
            resp = self.client.post(f"/student/chat/{conversation.pk}/send/", {"content": "hi"})
            self.assertEqual(resp.status_code, 302)
        resp = self.client.post(
            f"/student/chat/{conversation.pk}/send/", {"content": "one too many"}
        )
        self.assertEqual(resp.status_code, 429)

    def test_rate_limit_is_scoped_per_user(self):
        conversation = Conversation.objects.create(student=self.student, course=self.course)
        other_conversation = Conversation.objects.create(
            student=self.other_student, course=self.course
        )
        self.client.force_login(self.student)
        limit = SendMessageView.rate_limit_count
        for _ in range(limit):
            self.client.post(f"/student/chat/{conversation.pk}/send/", {"content": "hi"})
        # self.student is now throttled, but other_student has made zero
        # requests of their own — a shared/global counter would wrongly
        # throttle them too.
        self.client.logout()
        self.client.force_login(self.other_student)
        resp = self.client.post(
            f"/student/chat/{other_conversation.pk}/send/", {"content": "hello"}
        )
        self.assertEqual(resp.status_code, 302)

    def test_oversized_attachment_rejected_by_model_validation(self):
        from django.core.exceptions import ValidationError

        oversized = SimpleUploadedFile(
            "big.png", b"x" * (16 * 1024 * 1024), content_type="image/png"
        )
        conversation = Conversation.objects.create(student=self.student, course=self.course)
        msg = Message(
            conversation=conversation, sender=Message.Sender.STUDENT,
            intent=Intent.HOMEWORK_EVAL, attachment=oversized,
        )
        with self.assertRaises(ValidationError):
            msg.full_clean()

    def test_wrong_extension_attachment_rejected_by_model_validation(self):
        from django.core.exceptions import ValidationError

        bad = SimpleUploadedFile("script.exe", b"not really an exe", content_type="application/octet-stream")
        conversation = Conversation.objects.create(student=self.student, course=self.course)
        msg = Message(
            conversation=conversation, sender=Message.Sender.STUDENT,
            intent=Intent.HOMEWORK_EVAL, attachment=bad,
        )
        with self.assertRaises(ValidationError):
            msg.full_clean()

    def test_well_formed_attachment_passes_validation(self):
        img = Image.new("RGB", (4, 4), color="red")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        upload = SimpleUploadedFile("hw.png", buf.getvalue(), content_type="image/png")
        conversation = Conversation.objects.create(student=self.student, course=self.course)
        msg = Message(
            conversation=conversation, sender=Message.Sender.STUDENT,
            intent=Intent.HOMEWORK_EVAL, attachment=upload,
        )
        msg.full_clean()  # must not raise


class RagRetrievalTests(ChatTestBase):
    """chat.rag.retrieve_relevant_chunks — real cosine-distance query against real Chunk rows."""

    @patch("chat.rag.generate_embedding")
    def test_returns_only_the_chunk_within_the_relevance_threshold(self, mock_embed):
        close = self._make_chunk(text="Binary search trees are...", embedding=_vector(0))
        self._make_chunk(text="Totally unrelated topic.", embedding=_vector(1))
        mock_embed.return_value = EmbeddingResult(vector=_vector(0), provider="mock", model="mock")

        results = retrieve_relevant_chunks(course=self.course, query_text="explain BSTs")

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].chunk.pk, close.pk)
        self.assertLessEqual(results[0].distance, MAX_RELEVANT_DISTANCE)

    @patch("chat.rag.generate_embedding")
    def test_nothing_relevant_returns_empty_list(self, mock_embed):
        self._make_chunk(text="Totally unrelated topic.", embedding=_vector(1))
        mock_embed.return_value = EmbeddingResult(vector=_vector(0), provider="mock", model="mock")

        self.assertEqual(retrieve_relevant_chunks(course=self.course, query_text="anything"), [])

    @patch("chat.rag.generate_embedding")
    def test_unembedded_and_superseded_chunks_are_excluded(self, mock_embed):
        self._make_chunk(text="Not yet embedded.", embedding=None)
        self._make_chunk(text="Superseded version.", embedding=_vector(0), is_current=False)
        mock_embed.return_value = EmbeddingResult(vector=_vector(0), provider="mock", model="mock")

        self.assertEqual(retrieve_relevant_chunks(course=self.course, query_text="anything"), [])

    @patch("chat.rag.generate_embedding")
    def test_chunk_from_another_course_is_excluded(self, mock_embed):
        other_course = Course.objects.create(
            department=self.course.department, owner=self.faculty, title="OS", code="CSE311",
        )
        self._make_chunk(text="Right topic, wrong course.", embedding=_vector(0), course=other_course)
        mock_embed.return_value = EmbeddingResult(vector=_vector(0), provider="mock", model="mock")

        self.assertEqual(retrieve_relevant_chunks(course=self.course, query_text="anything"), [])


class HandleRagTests(ChatTestBase):
    """chat.services.handle_rag — the 3 honest outcomes (Week 6 docstring)."""

    def test_embedding_not_configured_is_the_week5_message(self):
        # No mocking: llm.generate_embedding is still a real Week 2 stub.
        reply = handle_rag(self.course, "Explain binary search trees")
        self.assertIn("can't generate a real answer yet", reply["content"])
        self.assertEqual(reply["citations"], [])
        self.assertFalse(reply["needs_faculty_attention"])

    @patch("chat.services.retrieve_relevant_chunks")
    def test_nothing_relevant_refuses_and_flags_rather_than_guesses(self, mock_retrieve):
        mock_retrieve.return_value = []
        reply = handle_rag(self.course, "Explain something obscure")
        self.assertIn("don't want to guess", reply["content"])
        self.assertEqual(reply["citations"], [])
        self.assertTrue(reply["needs_faculty_attention"])

    @patch("chat.services.retrieve_relevant_chunks")
    def test_relevant_material_found_but_generate_text_still_unconfigured(self, mock_retrieve):
        chunk = self._make_chunk(text="Binary search trees are a...", embedding=_vector(0))
        retrieved_item = RetrievedChunk(chunk=chunk, distance=0.0)
        mock_retrieve.return_value = [retrieved_item]

        reply = handle_rag(self.course, "Explain binary search trees")

        self.assertIn("found material that looks relevant", reply["content"])
        self.assertIn(chunk.source_file.name, reply["content"])
        self.assertEqual(reply["citations"], [retrieved_item.citation])
        self.assertFalse(reply["needs_faculty_attention"])


class SolutionFormatTests(ChatTestBase):
    """chat.services._handle_solution_format, dispatched via handle_structured_data."""

    def test_no_solution_format_uploaded_yet(self):
        reply = handle_structured_data(self.course, "can I see the answer format?")
        self.assertIn("hasn't shared a solution/answer format", reply["content"])
        self.assertEqual(reply["citations"], [])

    def test_uploaded_solution_formats_are_listed_with_citations(self):
        sf = SolutionFormat.objects.create(
            course=self.course, uploaded_by=self.faculty, title="Q3 model answer",
            note="Full marks structure", image=_tiny_png(),
        )
        reply = handle_structured_data(self.course, "show me a model answer please")
        self.assertIn("Q3 model answer", reply["content"])
        self.assertIn("Full marks structure", reply["content"])
        self.assertEqual(reply["citations"], [{"solution_format_id": sf.pk, "title": sf.title}])

    def test_schedule_keyword_is_unaffected_by_the_new_branch(self):
        reply = handle_structured_data(self.course, "what room is the exam in?")
        self.assertIn("Routine & Exam Conflict Resolver", reply["content"])


class FacultySolutionFormatViewTests(ChatTestBase):
    def test_faculty_can_upload_to_own_course(self):
        self.client.force_login(self.faculty)
        resp = self.client.post(
            f"/faculty/chat/solution-formats/{self.course.pk}/upload/",
            {"title": "Midterm format", "note": "", "image": _tiny_png()},
        )
        self.assertRedirects(resp, f"/faculty/chat/solution-formats/{self.course.pk}/")
        self.assertTrue(SolutionFormat.objects.filter(course=self.course, title="Midterm format").exists())

    def test_faculty_cannot_upload_to_another_faculty_members_course(self):
        other_faculty = User.objects.create_user(
            username="fac2", password="pw", role="faculty", department=self.course.department
        )
        other_course = Course.objects.create(
            department=self.course.department, owner=other_faculty, title="OS", code="CSE311"
        )
        self.client.force_login(self.faculty)
        resp = self.client.post(
            f"/faculty/chat/solution-formats/{other_course.pk}/upload/",
            {"title": "x", "note": "", "image": _tiny_png()},
        )
        self.assertEqual(resp.status_code, 404)

    def test_list_view_shows_uploaded_formats(self):
        SolutionFormat.objects.create(
            course=self.course, uploaded_by=self.faculty, title="Sample paper", image=_tiny_png()
        )
        self.client.force_login(self.faculty)
        resp = self.client.get(f"/faculty/chat/solution-formats/{self.course.pk}/")
        self.assertContains(resp, "Sample paper")

    def test_student_forbidden(self):
        self.client.force_login(self.student)
        resp = self.client.get(f"/faculty/chat/solution-formats/{self.course.pk}/")
        self.assertEqual(resp.status_code, 403)


class FacultyChatReviewViewTests(ChatTestBase):
    def test_only_flagged_conversations_are_listed_identified(self):
        flagged_conv = Conversation.objects.create(student=self.student, course=self.course)
        Message.objects.create(
            conversation=flagged_conv, sender=Message.Sender.ASSISTANT,
            needs_faculty_attention=True,
        )
        quiet_conv = Conversation.objects.create(student=self.other_student, course=self.course)
        Message.objects.create(
            conversation=quiet_conv, sender=Message.Sender.ASSISTANT, needs_faculty_attention=False
        )

        self.client.force_login(self.faculty)
        resp = self.client.get("/faculty/chat/review/")

        self.assertEqual(list(resp.context["escalated_conversations"]), [flagged_conv])

    def test_intent_breakdown_counts_student_messages_by_intent(self):
        conv = Conversation.objects.create(student=self.student, course=self.course)
        Message.objects.create(
            conversation=conv, sender=Message.Sender.STUDENT, intent=Intent.RAG, content="a"
        )
        Message.objects.create(
            conversation=conv, sender=Message.Sender.STUDENT, intent=Intent.RAG, content="b"
        )
        Message.objects.create(
            conversation=conv, sender=Message.Sender.STUDENT, intent=Intent.ESCALATION, content="c"
        )

        self.client.force_login(self.faculty)
        resp = self.client.get("/faculty/chat/review/")
        counts = {row["intent"]: row["count"] for row in resp.context["intent_breakdown"]}
        self.assertEqual(counts[Intent.RAG], 2)
        self.assertEqual(counts[Intent.ESCALATION], 1)

    def test_opening_a_flagged_conversation_writes_an_audit_log_entry(self):
        conv = Conversation.objects.create(student=self.student, course=self.course)
        Message.objects.create(
            conversation=conv, sender=Message.Sender.ASSISTANT, needs_faculty_attention=True
        )
        self.client.force_login(self.faculty)
        resp = self.client.get(f"/faculty/chat/review/{conv.pk}/")
        self.assertEqual(resp.status_code, 200)
        entry = AuditLog.objects.get(action="chat_identified_view")
        self.assertEqual(entry.actor, self.faculty)
        self.assertEqual(entry.target_id, str(conv.pk))

    def test_unflagged_conversation_detail_404s_even_for_the_owning_faculty(self):
        conv = Conversation.objects.create(student=self.student, course=self.course)
        Message.objects.create(
            conversation=conv, sender=Message.Sender.ASSISTANT, needs_faculty_attention=False
        )
        self.client.force_login(self.faculty)
        resp = self.client.get(f"/faculty/chat/review/{conv.pk}/")
        self.assertEqual(resp.status_code, 404)

    def test_other_faculty_members_flagged_conversation_404s(self):
        other_faculty = User.objects.create_user(
            username="fac3", password="pw", role="faculty", department=self.course.department
        )
        other_course = Course.objects.create(
            department=self.course.department, owner=other_faculty, title="OS", code="CSE399"
        )
        conv = Conversation.objects.create(student=self.student, course=other_course)
        Message.objects.create(
            conversation=conv, sender=Message.Sender.ASSISTANT, needs_faculty_attention=True
        )
        self.client.force_login(self.faculty)
        resp = self.client.get(f"/faculty/chat/review/{conv.pk}/")
        self.assertEqual(resp.status_code, 404)

    def test_student_forbidden_from_review_screen(self):
        self.client.force_login(self.student)
        resp = self.client.get("/faculty/chat/review/")
        self.assertEqual(resp.status_code, 403)

    # --- Week 7: chat-insights extensions (struggle flag, repeated
    # questions, activity-by-day) -------------------------------------

    def test_struggling_students_only_surfaced_at_or_above_the_threshold(self):
        conv = Conversation.objects.create(student=self.student, course=self.course)
        quiet_conv = Conversation.objects.create(student=self.other_student, course=self.course)

        # 3 flagged messages for self.student -> meets STRUGGLE_FLAG_THRESHOLD.
        for i in range(3):
            Message.objects.create(
                conversation=conv, sender=Message.Sender.STUDENT,
                content=f"q{i}", needs_faculty_attention=True,
            )
        # Only 1 flagged message for other_student -> below threshold.
        Message.objects.create(
            conversation=quiet_conv, sender=Message.Sender.STUDENT,
            content="q", needs_faculty_attention=True,
        )

        self.client.force_login(self.faculty)
        resp = self.client.get("/faculty/chat/review/")
        rows = list(resp.context["struggling_students"])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["conversation__student__username"], self.student.username)
        self.assertEqual(rows[0]["flag_count"], 3)

    def test_repeated_questions_counts_exact_text_matches(self):
        conv = Conversation.objects.create(student=self.student, course=self.course)
        other_conv = Conversation.objects.create(student=self.other_student, course=self.course)
        Message.objects.create(
            conversation=conv, sender=Message.Sender.STUDENT, content="what is a hash map?"
        )
        Message.objects.create(
            conversation=other_conv, sender=Message.Sender.STUDENT, content="what is a hash map?"
        )
        Message.objects.create(
            conversation=conv, sender=Message.Sender.STUDENT, content="asked only once"
        )

        self.client.force_login(self.faculty)
        resp = self.client.get("/faculty/chat/review/")
        rows = {row["content"]: row["count"] for row in resp.context["repeated_questions"]}
        self.assertEqual(rows.get("what is a hash map?"), 2)
        self.assertNotIn("asked only once", rows)

    def test_activity_by_day_counts_student_messages_within_the_window(self):
        conv = Conversation.objects.create(student=self.student, course=self.course)
        Message.objects.create(conversation=conv, sender=Message.Sender.STUDENT, content="a")
        Message.objects.create(conversation=conv, sender=Message.Sender.STUDENT, content="b")
        # An assistant message must not count toward student activity.
        Message.objects.create(conversation=conv, sender=Message.Sender.ASSISTANT, content="reply")

        self.client.force_login(self.faculty)
        resp = self.client.get("/faculty/chat/review/")
        rows = list(resp.context["activity_by_day"])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["count"], 2)


class FacultyDirectMessageTests(ChatTestBase):
    def test_student_message_is_private_and_notifies_only_the_selected_faculty(self):
        other_faculty = User.objects.create_user(
            username="fac_other", password="pw", role="faculty", department=self.course.department
        )
        self.client.force_login(self.student)
        response = self.client.post(
            reverse("direct_messages:student_compose"),
            {
                "faculty": self.faculty.pk,
                "subject": "Question about class",
                "content": "Could you clarify the assignment?",
            },
        )
        thread = FacultyMessageThread.objects.get()
        self.assertRedirects(
            response, reverse("direct_messages:student_thread", args=[thread.pk])
        )
        self.assertEqual(thread.faculty, self.faculty)
        self.assertEqual(thread.messages.get().sender, self.student)

        from notifications.models import Notification

        notification = Notification.objects.get(recipient=self.faculty)
        self.assertEqual(notification.category, Notification.Category.STUDENT_MESSAGE)
        self.assertEqual(notification.link, reverse("direct_messages:faculty_thread", args=[thread.pk]))

        self.client.force_login(other_faculty)
        self.assertEqual(
            self.client.get(reverse("direct_messages:faculty_thread", args=[thread.pk])).status_code,
            404,
        )
        self.client.force_login(self.other_student)
        self.assertEqual(
            self.client.get(reverse("direct_messages:student_thread", args=[thread.pk])).status_code,
            404,
        )

    def test_faculty_reply_is_visible_to_student_and_notifies_them(self):
        thread = FacultyMessageThread.objects.create(
            student=self.student,
            faculty=self.faculty,
            subject="Question about class",
        )
        FacultyMessageEntry.objects.create(
            thread=thread, sender=self.student, content="Could you clarify the assignment?"
        )
        self.client.force_login(self.faculty)
        response = self.client.post(
            reverse("direct_messages:faculty_thread", args=[thread.pk]),
            {"content": "Yes, use the examples from lecture two."},
        )
        self.assertRedirects(
            response, reverse("direct_messages:faculty_thread", args=[thread.pk])
        )
        from notifications.models import Notification

        notification = Notification.objects.get(recipient=self.student)
        self.assertEqual(notification.category, Notification.Category.FACULTY_REPLY)
        self.assertEqual(notification.link, reverse("direct_messages:student_thread", args=[thread.pk]))

        self.client.force_login(self.student)
        response = self.client.get(reverse("direct_messages:student_thread", args=[thread.pk]))
        self.assertContains(response, "Yes, use the examples from lecture two.")
