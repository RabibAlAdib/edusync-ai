"""
evaluation app tests (Week 7).

Mocks only `llm.services.analyze_image` (the real external-LLM boundary) so
the signal dispatch (chat.signals.homework_evaluated -> evaluation.signals'
receiver -> evaluation.services.create_pending_evaluation) runs for real
end-to-end, same "mock the LLM boundary, not the logic" principle as the
rest of this project's test suite (see chat/tests.py's own docstring).
"""

from __future__ import annotations

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase

from accounts.models import Department
from chat.intents import Intent
from chat.models import Conversation, Message
from courses.models import Course, Enrollment
from llm.services import VisionAnalysisResult

from .models import Evaluation
from .services import create_pending_evaluation, parse_suggested_score

User = get_user_model()


class ParseSuggestedScoreTests(TestCase):
    def test_parses_a_clear_score_line(self):
        self.assertEqual(parse_suggested_score("Great work. Score: 85/100"), 85)

    def test_parses_grade_wording_too(self):
        self.assertEqual(parse_suggested_score("Grade: 9/10"), 90)

    def test_returns_none_when_no_pattern_present(self):
        self.assertIsNone(parse_suggested_score("This looks mostly correct, nice job."))

    def test_returns_none_when_score_exceeds_denominator(self):
        self.assertIsNone(parse_suggested_score("Score: 120/100"))

    def test_returns_none_when_denominator_is_zero(self):
        self.assertIsNone(parse_suggested_score("Score: 5/0"))

    def test_normalizes_onto_a_custom_max_score(self):
        self.assertEqual(parse_suggested_score("Score: 8/10", max_score=50), 40)


class EvaluationTestBase(TestCase):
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

    def _homework_message(self, *, student=None, conversation=None):
        student = student or self.student
        conversation = conversation or Conversation.objects.create(student=student, course=self.course)
        upload = SimpleUploadedFile("hw.png", b"fake-image-bytes", content_type="image/png")
        return Message.objects.create(
            conversation=conversation, sender=Message.Sender.STUDENT,
            intent=Intent.HOMEWORK_EVAL, attachment=upload,
        )


class CreatePendingEvaluationTests(EvaluationTestBase):
    """evaluation.services.create_pending_evaluation — the direct unit, no signal involved."""

    def test_creates_a_pending_row_with_parsed_score(self):
        message = self._homework_message()
        evaluation = create_pending_evaluation(
            message=message, feedback_text="Looks correct overall. Score: 72/100"
        )
        self.assertEqual(evaluation.status, Evaluation.Status.PENDING)
        self.assertEqual(evaluation.ai_suggested_score, 72)
        self.assertEqual(evaluation.ai_feedback, "Looks correct overall. Score: 72/100")
        self.assertEqual(evaluation.student, self.student)
        self.assertEqual(evaluation.course, self.course)

    def test_creates_a_pending_row_even_when_no_score_is_parseable(self):
        message = self._homework_message()
        evaluation = create_pending_evaluation(message=message, feedback_text="Good attempt.")
        self.assertIsNone(evaluation.ai_suggested_score)
        self.assertEqual(evaluation.ai_feedback, "Good attempt.")


class HomeworkEvaluatedSignalTests(EvaluationTestBase):
    """chat.services.handle_homework_eval -> homework_evaluated -> this app's receiver,
    exercised through generate_reply exactly as a real request would trigger it."""

    @patch("chat.services.analyze_image")
    def test_real_vision_success_creates_a_pending_evaluation_via_the_signal(self, mock_analyze):
        mock_analyze.return_value = VisionAnalysisResult(
            text="Nice work. Score: 90/100", provider="mock", model="mock"
        )
        message = self._homework_message()

        from chat.services import generate_reply
        reply = generate_reply(student_message=message)

        self.assertEqual(reply["content"], "Nice work. Score: 90/100")
        evaluation = Evaluation.objects.get(message=message)
        self.assertEqual(evaluation.ai_suggested_score, 90)
        self.assertEqual(evaluation.status, Evaluation.Status.PENDING)

    def test_llm_not_configured_path_creates_nothing(self):
        # No mocking: llm.analyze_image is still the real Week 2 stub that
        # raises LLMNotConfiguredError — the signal must never fire here.
        message = self._homework_message()

        from chat.services import generate_reply
        generate_reply(student_message=message)

        self.assertFalse(Evaluation.objects.filter(message=message).exists())


class FacultyEvaluationListViewTests(EvaluationTestBase):
    def test_pending_and_reviewed_are_split_and_scoped_to_own_courses(self):
        other_faculty = User.objects.create_user(
            username="fac2", password="pw", role="faculty", department=self.course.department
        )
        other_course = Course.objects.create(
            department=self.course.department, owner=other_faculty, title="OS", code="CSE311"
        )
        pending = Evaluation.objects.create(
            message=self._homework_message(), course=self.course, student=self.student,
        )
        reviewed = Evaluation.objects.create(
            message=self._homework_message(), course=self.course, student=self.student,
            status=Evaluation.Status.APPROVED, final_score=80,
        )
        Evaluation.objects.create(
            message=self._homework_message(), course=other_course, student=self.student,
        )

        self.client.force_login(self.faculty)
        resp = self.client.get("/faculty/evaluations/")
        self.assertEqual(list(resp.context["pending"]), [pending])
        self.assertEqual(list(resp.context["reviewed"]), [reviewed])

    def test_student_forbidden(self):
        self.client.force_login(self.student)
        resp = self.client.get("/faculty/evaluations/")
        self.assertEqual(resp.status_code, 403)

    def test_anonymous_redirected(self):
        resp = self.client.get("/faculty/evaluations/")
        self.assertEqual(resp.status_code, 302)


class FacultyEvaluationReviewViewTests(EvaluationTestBase):
    def test_other_faculty_members_evaluation_404s(self):
        other_faculty = User.objects.create_user(
            username="fac2", password="pw", role="faculty", department=self.course.department
        )
        other_course = Course.objects.create(
            department=self.course.department, owner=other_faculty, title="OS", code="CSE311"
        )
        evaluation = Evaluation.objects.create(
            message=self._homework_message(), course=other_course, student=self.student,
        )
        self.client.force_login(self.faculty)
        resp = self.client.get(f"/faculty/evaluations/{evaluation.pk}/")
        self.assertEqual(resp.status_code, 404)

    def test_entering_the_ai_suggested_score_as_is_records_approved(self):
        evaluation = Evaluation.objects.create(
            message=self._homework_message(), course=self.course, student=self.student,
            ai_suggested_score=85, ai_feedback="Score: 85/100",
        )
        self.client.force_login(self.faculty)
        resp = self.client.post(
            f"/faculty/evaluations/{evaluation.pk}/",
            {"final_score": 85, "faculty_feedback": "Agreed."},
        )
        self.assertRedirects(resp, "/faculty/evaluations/")
        evaluation.refresh_from_db()
        self.assertEqual(evaluation.status, Evaluation.Status.APPROVED)
        self.assertEqual(evaluation.final_score, 85)
        self.assertEqual(evaluation.reviewed_by, self.faculty)
        self.assertIsNotNone(evaluation.reviewed_at)

    def test_entering_a_different_score_records_overridden(self):
        evaluation = Evaluation.objects.create(
            message=self._homework_message(), course=self.course, student=self.student,
            ai_suggested_score=85, ai_feedback="Score: 85/100",
        )
        self.client.force_login(self.faculty)
        resp = self.client.post(
            f"/faculty/evaluations/{evaluation.pk}/",
            {"final_score": 60, "faculty_feedback": "Missed a step."},
        )
        self.assertRedirects(resp, "/faculty/evaluations/")
        evaluation.refresh_from_db()
        self.assertEqual(evaluation.status, Evaluation.Status.OVERRIDDEN)
        self.assertEqual(evaluation.final_score, 60)

    def test_no_ai_suggested_score_and_entering_a_score_still_records_overridden(self):
        # ai_suggested_score is None; any entered final_score != None, so
        # this is correctly an override, never a spurious "approved".
        evaluation = Evaluation.objects.create(
            message=self._homework_message(), course=self.course, student=self.student,
            ai_suggested_score=None, ai_feedback="Good attempt, no clear score given.",
        )
        self.client.force_login(self.faculty)
        resp = self.client.post(
            f"/faculty/evaluations/{evaluation.pk}/", {"final_score": 70, "faculty_feedback": ""}
        )
        self.assertRedirects(resp, "/faculty/evaluations/")
        evaluation.refresh_from_db()
        self.assertEqual(evaluation.status, Evaluation.Status.OVERRIDDEN)

    def test_student_forbidden(self):
        evaluation = Evaluation.objects.create(
            message=self._homework_message(), course=self.course, student=self.student,
        )
        self.client.force_login(self.student)
        resp = self.client.get(f"/faculty/evaluations/{evaluation.pk}/")
        self.assertEqual(resp.status_code, 403)


class StudentAssignmentsViewTests(EvaluationTestBase):
    def test_pending_is_hidden_from_the_detailed_list_but_counted(self):
        Evaluation.objects.create(
            message=self._homework_message(), course=self.course, student=self.student,
        )
        self.client.force_login(self.student)
        resp = self.client.get("/student/assignments/")
        self.assertEqual(list(resp.context["evaluations"]), [])
        self.assertEqual(resp.context["pending_count"], 1)

    def test_reviewed_evaluation_is_shown(self):
        evaluation = Evaluation.objects.create(
            message=self._homework_message(), course=self.course, student=self.student,
            status=Evaluation.Status.APPROVED, final_score=90, faculty_feedback="Nice work.",
        )
        self.client.force_login(self.student)
        resp = self.client.get("/student/assignments/")
        self.assertEqual(list(resp.context["evaluations"]), [evaluation])
        self.assertContains(resp, "Nice work.")

    def test_another_students_evaluations_are_not_visible(self):
        Evaluation.objects.create(
            message=self._homework_message(student=self.other_student),
            course=self.course, student=self.other_student,
            status=Evaluation.Status.APPROVED, final_score=90,
        )
        self.client.force_login(self.student)
        resp = self.client.get("/student/assignments/")
        self.assertEqual(list(resp.context["evaluations"]), [])
        self.assertEqual(resp.context["pending_count"], 0)

    def test_faculty_forbidden(self):
        self.client.force_login(self.faculty)
        resp = self.client.get("/student/assignments/")
        self.assertEqual(resp.status_code, 403)
