from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import Department
from courses.models import Course

from .models import (
    BlackoutPeriod,
    Building,
    ExamConstraint,
    Floor,
    Room,
    SchedulingAgentAssignment,
    TimeSlot,
)

User = get_user_model()


class SchedulerTestBase(TestCase):
    """Shared fixture: one building/floor/room, two departments, one
    Admin, two Faculty (one per department), one course each."""

    def setUp(self):
        self.cse = Department.objects.create(code="CSE", name="Computer Science & Engineering")
        self.eee = Department.objects.create(code="EEE", name="Electrical & Electronic Engineering")

        self.admin = User.objects.create_user(username="admin1", password="pw", role="admin")
        self.faculty_cse = User.objects.create_user(
            username="fac_cse", password="pw", role="faculty", department=self.cse
        )
        self.faculty_eee = User.objects.create_user(
            username="fac_eee", password="pw", role="faculty", department=self.eee
        )

        # A standalone building/floor/room, distinct from the 3 real
        # buildings migration 0002_seed_campus already seeds into every
        # test database — reusing "JUB" here would collide with that seed.
        self.building = Building.objects.create(code="TST", name="Test Building")
        self.floor = Floor.objects.create(building=self.building, floor_number=4)
        self.room = Room.objects.create(floor=self.floor, room_number="401", capacity=60)

        self.course_cse = Course.objects.create(
            department=self.cse, owner=self.faculty_cse, title="Algorithms", code="CSE327"
        )
        self.course_eee = Course.objects.create(
            department=self.eee, owner=self.faculty_eee, title="Circuits", code="EEE201"
        )


class AdminBuildingsRoomsTests(SchedulerTestBase):
    def test_non_admin_rejected(self):
        self.client.login(username="fac_cse", password="pw")
        resp = self.client.get(reverse("scheduler:admin_buildings_rooms"))
        self.assertEqual(resp.status_code, 403)

    def test_admin_sees_seeded_room(self):
        # Filter down to the test building — the real campus seed (158
        # rooms) pushes an unfiltered TST-401 onto a later paginated page.
        self.client.login(username="admin1", password="pw")
        resp = self.client.get(reverse("scheduler:admin_buildings_rooms"), {"building": self.building.pk})
        self.assertContains(resp, "TST-401")

    def test_room_type_filter_narrows_table(self):
        Room.objects.create(
            floor=self.floor, room_number="402", capacity=30, room_type=Room.RoomType.COMPUTER_LAB
        )
        self.client.login(username="admin1", password="pw")
        resp = self.client.get(
            reverse("scheduler:admin_buildings_rooms"),
            {"building": self.building.pk, "room_type": "computer_lab"},
        )
        self.assertContains(resp, "TST-402")
        self.assertNotContains(resp, "TST-401")

    def test_admin_can_add_a_room(self):
        self.client.login(username="admin1", password="pw")
        resp = self.client.post(
            reverse("scheduler:admin_room_create"),
            {
                "floor": self.floor.pk,
                "room_number": "501",
                "capacity": 40,
                "room_type": Room.RoomType.STANDARD_CLASSROOM,
                "status": Room.Status.ACTIVE,
                "equipment_text": "projector, 30_pcs",
            },
        )
        self.assertRedirects(resp, reverse("scheduler:admin_buildings_rooms"))
        # room_number alone isn't unique across the seeded campus (every
        # building has its own "501") — scope to this test's own floor.
        room = Room.objects.get(floor=self.floor, room_number="501")
        self.assertEqual(room.equipment_flags, ["projector", "30_pcs"])

    def test_admin_can_edit_a_room(self):
        self.client.login(username="admin1", password="pw")
        resp = self.client.post(
            reverse("scheduler:admin_room_edit", args=[self.room.pk]),
            {
                "floor": self.floor.pk,
                "room_number": "401",
                "capacity": 999,
                "room_type": Room.RoomType.STANDARD_CLASSROOM,
                "status": Room.Status.UNDER_MAINTENANCE,
                "equipment_text": "",
            },
        )
        self.assertRedirects(resp, reverse("scheduler:admin_buildings_rooms"))
        self.room.refresh_from_db()
        self.assertEqual(self.room.capacity, 999)
        self.assertEqual(self.room.status, Room.Status.UNDER_MAINTENANCE)


class AdminSchedulerSetupTests(SchedulerTestBase):
    def test_admin_can_add_a_time_slot(self):
        self.client.login(username="admin1", password="pw")
        resp = self.client.post(
            reverse("scheduler:admin_time_slot_create"),
            {
                "exam_period": "2026-Fall-Finals",
                "slot_index": 1,
                "date": "2026-12-08",
                "start_time": "09:00",
                "end_time": "11:00",
            },
        )
        self.assertRedirects(resp, reverse("scheduler:admin_scheduler_setup"))
        self.assertTrue(TimeSlot.objects.filter(exam_period="2026-Fall-Finals", slot_index=1).exists())

    def test_admin_can_add_a_blackout_period_for_whole_day(self):
        self.client.login(username="admin1", password="pw")
        resp = self.client.post(
            reverse("scheduler:admin_blackout_create"),
            {"exam_period": "2026-Fall-Finals", "date": "2026-12-10", "reason": "Holiday"},
        )
        self.assertRedirects(resp, reverse("scheduler:admin_scheduler_setup"))
        bp = BlackoutPeriod.objects.get(date="2026-12-10")
        self.assertIsNone(bp.time_slot)

    def test_admin_can_upload_a_historical_dataset(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.client.login(username="admin1", password="pw")
        upload = SimpleUploadedFile("past.csv", b"course,date\nCSE327,2025-12-01", content_type="text/csv")
        resp = self.client.post(
            reverse("scheduler:admin_dataset_upload"),
            {"exam_period": "2025-Fall-Finals", "file": upload},
        )
        self.assertRedirects(resp, reverse("scheduler:admin_scheduler_setup"))
        self.assertTrue(self.admin.uploaded_historical_datasets.exists())


class AdminAgentAssignmentTests(SchedulerTestBase):
    def test_admin_can_assign_an_agent_by_department(self):
        self.client.login(username="admin1", password="pw")
        resp = self.client.post(
            reverse("scheduler:admin_agent_assignment_create"),
            {"agent": self.faculty_cse.pk, "department": self.cse.pk, "faculty": ""},
        )
        self.assertRedirects(resp, reverse("scheduler:admin_agent_assignments"))
        self.assertTrue(
            SchedulingAgentAssignment.objects.filter(
                agent=self.faculty_cse, department=self.cse, active=True
            ).exists()
        )

    def test_reassigning_the_same_department_deactivates_the_prior_one(self):
        first = SchedulingAgentAssignment.objects.create(
            agent=self.faculty_cse, department=self.cse, assigned_by=self.admin
        )
        self.client.login(username="admin1", password="pw")
        self.client.post(
            reverse("scheduler:admin_agent_assignment_create"),
            {"agent": self.faculty_eee.pk, "department": self.cse.pk, "faculty": ""},
        )
        first.refresh_from_db()
        self.assertFalse(first.active)
        self.assertTrue(
            SchedulingAgentAssignment.objects.filter(
                agent=self.faculty_eee, department=self.cse, active=True
            ).exists()
        )

    def test_both_department_and_faculty_rejected(self):
        self.client.login(username="admin1", password="pw")
        resp = self.client.post(
            reverse("scheduler:admin_agent_assignment_create"),
            {"agent": self.faculty_cse.pk, "department": self.cse.pk, "faculty": self.faculty_eee.pk},
        )
        self.assertRedirects(resp, reverse("scheduler:admin_agent_assignments"))
        self.assertFalse(SchedulingAgentAssignment.objects.exists())


class FacultyConstraintTests(SchedulerTestBase):
    def test_faculty_sees_only_their_own_courses_on_the_form(self):
        self.client.login(username="fac_cse", password="pw")
        resp = self.client.get(reverse("scheduler:faculty_constraint_create"))
        self.assertContains(resp, "CSE327")
        self.assertNotContains(resp, "EEE201")

    def test_faculty_can_submit_a_constraint(self):
        self.client.login(username="fac_cse", password="pw")
        resp = self.client.post(
            reverse("scheduler:faculty_constraint_create"),
            {
                "course": self.course_cse.pk,
                "exam_period": "2026-Fall-Finals",
                "preferred_dates_text": "2026-12-08, 2026-12-10",
                "min_capacity": 60,
                "required_room_type": "",
                "free_text_notes": "",
            },
        )
        self.assertRedirects(resp, reverse("scheduler:faculty_constraint_list"))
        constraint = ExamConstraint.objects.get(course=self.course_cse)
        self.assertEqual(constraint.submitted_by, self.faculty_cse)
        self.assertEqual(constraint.preferred_dates, ["2026-12-08", "2026-12-10"])
        self.assertEqual(constraint.status, ExamConstraint.Status.PENDING_AGENT_REVIEW)

    def test_faculty_cannot_submit_a_constraint_for_another_faculty_members_course(self):
        self.client.login(username="fac_cse", password="pw")
        resp = self.client.post(
            reverse("scheduler:faculty_constraint_create"),
            {
                "course": self.course_eee.pk,
                "exam_period": "2026-Fall-Finals",
                "preferred_dates_text": "",
                "min_capacity": 60,
                "required_room_type": "",
                "free_text_notes": "",
            },
        )
        self.assertEqual(resp.status_code, 200)  # form_invalid — queryset excludes it
        self.assertFalse(ExamConstraint.objects.exists())


class SchedulingAgentQueueTests(SchedulerTestBase):
    def setUp(self):
        super().setUp()
        self.constraint = ExamConstraint.objects.create(
            course=self.course_cse,
            submitted_by=self.faculty_cse,
            exam_period="2026-Fall-Finals",
            min_capacity=60,
        )

    def test_faculty_without_an_assignment_is_rejected(self):
        self.client.login(username="fac_eee", password="pw")
        resp = self.client.get(reverse("scheduler:agent_queue"))
        self.assertEqual(resp.status_code, 403)

    def test_assigned_agent_sees_scoped_submission(self):
        SchedulingAgentAssignment.objects.create(
            agent=self.faculty_eee, department=self.cse, assigned_by=self.admin
        )
        self.client.login(username="fac_eee", password="pw")
        resp = self.client.get(reverse("scheduler:agent_queue"))
        self.assertContains(resp, "CSE327")

    def test_agent_does_not_see_out_of_scope_submission(self):
        SchedulingAgentAssignment.objects.create(
            agent=self.faculty_eee, department=self.eee, assigned_by=self.admin
        )
        self.client.login(username="fac_eee", password="pw")
        resp = self.client.get(reverse("scheduler:agent_queue"))
        self.assertNotContains(resp, "CSE327")

    def test_agent_can_approve(self):
        SchedulingAgentAssignment.objects.create(
            agent=self.faculty_eee, department=self.cse, assigned_by=self.admin
        )
        self.client.login(username="fac_eee", password="pw")
        resp = self.client.post(reverse("scheduler:agent_approve", args=[self.constraint.pk]))
        self.assertRedirects(resp, reverse("scheduler:agent_queue"))
        self.constraint.refresh_from_db()
        self.assertEqual(self.constraint.status, ExamConstraint.Status.QUEUED_FOR_SOLVE)
        self.assertEqual(self.constraint.reviewed_by, self.faculty_eee)

    def test_agent_can_return_with_a_note(self):
        SchedulingAgentAssignment.objects.create(
            agent=self.faculty_eee, department=self.cse, assigned_by=self.admin
        )
        self.client.login(username="fac_eee", password="pw")
        resp = self.client.post(
            reverse("scheduler:agent_return", args=[self.constraint.pk]),
            {"note": "Please recheck the room type."},
        )
        self.assertRedirects(resp, reverse("scheduler:agent_queue"))
        self.constraint.refresh_from_db()
        self.assertEqual(self.constraint.status, ExamConstraint.Status.RETURNED_FOR_CORRECTION)
        self.assertEqual(self.constraint.agent_note, "Please recheck the room type.")
