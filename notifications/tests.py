"""
notifications app tests (Week 10).

Covers both directions end-to-end:
1. The three real call sites (scheduler.solver.publish_exam_period,
   scheduler.views.SchedulingAgentReturnView.post,
   evaluation.views.FacultyEvaluationReviewView.post) genuinely fire their
   signal only once their transaction commits — verified with
   TestCase.captureOnCommitCallbacks(execute=True), not by calling
   django.dispatch.Signal.send() directly, so a regression that moves the
   .send() back inside the transaction (defeating the whole point of
   Week 10's docstring promise) would be caught here.
2. The context processor and the list view, which is what a user actually
   sees.
"""

from __future__ import annotations

import datetime

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, TestCase
from django.urls import reverse

from accounts.models import Department
from chat.intents import Intent
from chat.models import Conversation, Message
from courses.models import Course, Enrollment
from evaluation.models import Evaluation
from notifications.context_processors import notifications as notifications_cp
from scheduler.models import (
    Building,
    ExamConstraint,
    Floor,
    Room,
    SchedulingAgentAssignment,
    TimeSlot,
)
from scheduler.solver import publish_exam_period, run_solver

from .models import Notification

User = get_user_model()


class NotificationsTestBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.cse = Department.objects.create(code="CSE", name="Computer Science & Engineering")
        cls.admin = User.objects.create_user(username="admin1", password="pw", role="admin")
        cls.faculty = User.objects.create_user(
            username="fac_cse", password="pw", role="faculty", department=cls.cse
        )
        cls.student = User.objects.create_user(
            username="stu1", password="pw", role="student", department=cls.cse
        )
        cls.course = Course.objects.create(
            department=cls.cse, owner=cls.faculty, title="Algorithms", code="CSE327"
        )
        Enrollment.objects.create(student=cls.student, course=cls.course)


class SchedulePublishedSignalTests(NotificationsTestBase):
    def setUp(self):
        self.building = Building.objects.create(code="TST", name="Test Building")
        self.floor = Floor.objects.create(building=self.building, floor_number=4)
        self.room = Room.objects.create(floor=self.floor, room_number="401", capacity=60)
        TimeSlot.objects.create(
            exam_period="Week10-Test",
            slot_index=1,
            date=datetime.date(2026, 12, 1),
            start_time="09:00",
            end_time="11:00",
        )
        self.constraint = ExamConstraint.objects.create(
            course=self.course,
            submitted_by=self.faculty,
            exam_period="Week10-Test",
            min_capacity=10,
            status=ExamConstraint.Status.QUEUED_FOR_SOLVE,
        )
        run_solver("Week10-Test", triggered_by=self.admin)

    def test_publish_notifies_owner_and_enrolled_students_only_after_commit(self):
        with self.captureOnCommitCallbacks(execute=True):
            publish_exam_period("Week10-Test", published_by=self.admin)

        owner_note = Notification.objects.get(recipient=self.faculty)
        self.assertEqual(owner_note.category, Notification.Category.SCHEDULE_PUBLISHED)
        self.assertIn("CSE327", owner_note.message)
        student_note = Notification.objects.get(recipient=self.student)
        self.assertEqual(student_note.category, Notification.Category.SCHEDULE_PUBLISHED)

    def test_signal_does_not_fire_without_commit_capture(self):
        # Without captureOnCommitCallbacks, TestCase's own wrapping
        # transaction never actually commits, so on_commit callbacks never
        # run — proving the notification really is deferred to commit
        # time rather than firing immediately inside publish_exam_period().
        publish_exam_period("Week10-Test", published_by=self.admin)
        self.assertFalse(Notification.objects.exists())


class ConstraintReturnedSignalTests(NotificationsTestBase):
    def setUp(self):
        self.constraint = ExamConstraint.objects.create(
            course=self.course,
            submitted_by=self.faculty,
            exam_period="2026-Fall-Finals",
            min_capacity=60,
        )
        SchedulingAgentAssignment.objects.create(
            agent=self.faculty, department=self.cse, assigned_by=self.admin
        )

    def test_returning_a_constraint_notifies_the_submitting_faculty(self):
        self.client.login(username="fac_cse", password="pw")
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client.post(
                reverse("scheduler:agent_return", args=[self.constraint.pk]),
                {"note": "Please recheck the room type."},
            )
        self.assertRedirects(resp, reverse("scheduler:agent_queue"))
        note = Notification.objects.get(recipient=self.faculty)
        self.assertEqual(note.category, Notification.Category.CONSTRAINT_RETURNED)
        self.assertIn("CSE327", note.message)


class EvaluationReviewedSignalTests(NotificationsTestBase):
    def _homework_message(self):
        conversation = Conversation.objects.create(student=self.student, course=self.course)
        upload = SimpleUploadedFile("hw.png", b"fake-image-bytes", content_type="image/png")
        return Message.objects.create(
            conversation=conversation, sender=Message.Sender.STUDENT,
            intent=Intent.HOMEWORK_EVAL, attachment=upload,
        )

    def test_reviewing_an_evaluation_notifies_the_student(self):
        evaluation = Evaluation.objects.create(
            message=self._homework_message(), course=self.course, student=self.student,
            ai_suggested_score=85, ai_feedback="Score: 85/100",
        )
        self.client.force_login(self.faculty)
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client.post(
                f"/faculty/evaluations/{evaluation.pk}/",
                {"final_score": 85, "faculty_feedback": "Agreed."},
            )
        self.assertRedirects(resp, "/faculty/evaluations/")
        note = Notification.objects.get(recipient=self.student)
        self.assertEqual(note.category, Notification.Category.EVALUATION_REVIEWED)
        self.assertIn("approved", note.message)


class NotificationContextProcessorTests(NotificationsTestBase):
    def test_anonymous_request_gets_no_keys(self):
        request = RequestFactory().get("/")
        request.user = type("Anon", (), {"is_authenticated": False})()
        self.assertEqual(notifications_cp(request), {})

    def test_authenticated_user_gets_unread_count_and_recent(self):
        Notification.objects.create(
            recipient=self.student, category=Notification.Category.EVALUATION_REVIEWED,
            message="A", link="/x/",
        )
        Notification.objects.create(
            recipient=self.student, category=Notification.Category.EVALUATION_REVIEWED,
            message="B", link="/y/", read=True,
        )
        request = RequestFactory().get("/")
        request.user = self.student
        ctx = notifications_cp(request)
        self.assertEqual(ctx["unread_notification_count"], 1)
        self.assertEqual(len(ctx["recent_notifications"]), 2)


class NotificationListViewTests(NotificationsTestBase):
    def test_login_required(self):
        resp = self.client.get(reverse("notifications:list"))
        self.assertEqual(resp.status_code, 302)

    def test_only_shows_own_notifications(self):
        Notification.objects.create(
            recipient=self.student, category=Notification.Category.EVALUATION_REVIEWED,
            message="Mine", link="/x/",
        )
        Notification.objects.create(
            recipient=self.faculty, category=Notification.Category.CONSTRAINT_RETURNED,
            message="Not mine", link="/y/",
        )
        self.client.login(username="stu1", password="pw")
        resp = self.client.get(reverse("notifications:list"))
        self.assertContains(resp, "Mine")
        self.assertNotContains(resp, "Not mine")

    def test_viewing_marks_shown_notifications_as_read(self):
        note = Notification.objects.create(
            recipient=self.student, category=Notification.Category.EVALUATION_REVIEWED,
            message="Mine", link="/x/", read=False,
        )
        self.client.login(username="stu1", password="pw")
        self.client.get(reverse("notifications:list"))
        note.refresh_from_db()
        self.assertTrue(note.read)
