"""
Chat app tests (Week 5).

Exercised against the real llm.services stub — generate_text/analyze_image
really do raise LLMNotConfiguredError today, so these tests assert the
honest fallback behavior that produces, not a mocked-out success path.
That's the one boundary these tests don't fake past, same reasoning as
ingestion/tests.py's docstring gives for its own LLM-adjacent tests.
"""

from __future__ import annotations

import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase

from accounts.models import AuditLog, Department
from courses.models import Course, Enrollment

from .intents import Intent, classify_intent
from .models import Conversation, Message
from .services import generate_reply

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
