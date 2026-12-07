import datetime

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import AuditLog, Department
from courses.models import Course, CourseCatalogEntry, CourseDepartment, CourseSchool, Enrollment
from university_data.models import FacultyCourseAssignment, UniversityDepartment, UniversityFaculty

from .models import (
    BlackoutPeriod,
    Building,
    ConflictReport,
    ExamConstraint,
    Floor,
    PublishedSchedule,
    Room,
    RoomRequest,
    SchedulingAgentAssignment,
    SolverRun,
    TimeSlot,
)
from .solver import publish_exam_period, run_solver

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

    def test_malformed_course_query_parameter_does_not_break_the_form(self):
        self.client.login(username="fac_cse", password="pw")
        response = self.client.get(
            reverse("scheduler:faculty_constraint_create"), {"course": "not-a-course-id"}
        )
        self.assertEqual(response.status_code, 200)

    def test_faculty_can_submit_a_constraint(self):
        self.client.login(username="fac_cse", password="pw")
        resp = self.client.post(
            reverse("scheduler:faculty_constraint_create"),
            {
                "course_selection": str(self.course_cse.pk),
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

    def test_imported_assigned_catalog_course_can_be_selected(self):
        school = CourseSchool.objects.create(title="Test School")
        catalog_department = CourseDepartment.objects.create(school=school, code="CSE")
        catalog_course = CourseCatalogEntry.objects.create(
            department=catalog_department,
            course_id="CSE303",
            cooffered_with="",
            credit_hour=3,
            course_name="Database Management",
            prerequisite_course="",
            credit=3,
        )
        dataset_department = UniversityDepartment.objects.create(
            code="CSE", name="Computer Science", school=school
        )
        profile = UniversityFaculty.objects.create(
            faculty_id="F54348",
            user=self.faculty_cse,
            school=school,
            name="Faculty Member",
            designation="Lecturer",
            room_no="OFC-1",
            email="faculty@example.test",
            department=dataset_department,
            origin="test",
        )
        FacultyCourseAssignment.objects.create(faculty=profile, course=catalog_course, position=1)
        self.client.login(username="fac_cse", password="pw")
        response = self.client.get(reverse("scheduler:faculty_constraint_create"))
        self.assertContains(response, "CSE303")
        self.assertContains(response, 'value="catalog:CSE303"')
        response = self.client.post(
            reverse("scheduler:faculty_constraint_create"),
            {
                "course_selection": "catalog:CSE303",
                "exam_period": "2026-Fall-Finals",
                "preferred_dates_text": "2026-12-08",
                "min_capacity": 45,
                "required_room_type": "",
                "free_text_notes": "",
            },
        )
        self.assertRedirects(response, reverse("scheduler:faculty_constraint_list"))
        constraint = ExamConstraint.objects.get(submitted_by=self.faculty_cse)
        self.assertIsNone(constraint.course)
        self.assertEqual(constraint.catalog_course, catalog_course)

    def test_preferred_dates_are_chosen_with_a_date_input(self):
        self.client.login(username="fac_cse", password="pw")
        response = self.client.get(reverse("scheduler:faculty_constraint_create"))
        self.assertContains(response, 'type="date" id="preferred-date-input"')
        self.assertContains(response, 'type="hidden" name="preferred_dates_text"')

    def test_faculty_cannot_submit_a_constraint_for_another_faculty_members_course(self):
        self.client.login(username="fac_cse", password="pw")
        resp = self.client.post(
            reverse("scheduler:faculty_constraint_create"),
            {
                "course_selection": str(self.course_eee.pk),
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
        self.assertRedirects(resp, reverse("portal:faculty_dashboard"))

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

    def test_agent_cannot_approve_an_out_of_scope_submission(self):
        SchedulingAgentAssignment.objects.create(
            agent=self.faculty_eee, department=self.eee, assigned_by=self.admin
        )
        self.client.login(username="fac_eee", password="pw")
        response = self.client.post(reverse("scheduler:agent_approve", args=[self.constraint.pk]))
        self.assertEqual(response.status_code, 404)
        self.constraint.refresh_from_db()
        self.assertEqual(self.constraint.status, ExamConstraint.Status.PENDING_AGENT_REVIEW)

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


class FacultyRoomRequestTests(SchedulerTestBase):
    def test_faculty_can_submit_a_matching_room_request_with_date_picker(self):
        lab = Room.objects.create(
            floor=self.floor,
            room_number="LAB1",
            capacity=30,
            room_type=Room.RoomType.COMPUTER_LAB,
        )
        self.client.login(username="fac_cse", password="pw")
        response = self.client.get(reverse("scheduler:faculty_room_request_create"))
        self.assertContains(response, 'type="date"')
        response = self.client.post(
            reverse("scheduler:faculty_room_request_create"),
            {
                "course_selection": str(self.course_cse.pk),
                "request_type": RoomRequest.RequestType.LAB_ROOM,
                "room": lab.pk,
                "requested_date": "2099-12-01",
                "start_time": "13:00",
                "end_time": "14:00",
                "notes": "Make-up lab session",
            },
        )
        self.assertRedirects(response, reverse("scheduler:faculty_room_request_list"))
        room_request = RoomRequest.objects.get()
        self.assertEqual(room_request.faculty, self.faculty_cse)
        self.assertEqual(room_request.room, lab)

    def test_room_request_rejects_room_type_mismatch(self):
        self.client.login(username="fac_cse", password="pw")
        response = self.client.post(
            reverse("scheduler:faculty_room_request_create"),
            {
                "course_selection": str(self.course_cse.pk),
                "request_type": RoomRequest.RequestType.LAB_ROOM,
                "room": self.room.pk,
                "requested_date": "2099-12-01",
                "start_time": "13:00",
                "end_time": "14:00",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Choose a room that matches")
        self.assertFalse(RoomRequest.objects.exists())


class SolverTestBase(SchedulerTestBase):
    """Adds a second room (different capacity) and a small time-slot
    vocabulary of its own ('Week9-Test') so these tests never collide
    with the real 158-room/other-exam-period data the campus seed and
    other test classes create."""

    def setUp(self):
        super().setUp()
        self.room_small = Room.objects.create(floor=self.floor, room_number="402", capacity=20)
        self.slot1 = TimeSlot.objects.create(
            exam_period="Week9-Test",
            slot_index=1,
            date=datetime.date(2026, 12, 1),
            start_time="09:00",
            end_time="11:00",
        )
        self.slot2 = TimeSlot.objects.create(
            exam_period="Week9-Test",
            slot_index=2,
            date=datetime.date(2026, 12, 1),
            start_time="13:00",
            end_time="15:00",
        )

    def _constraint(self, course, *, submitted_by=None, min_capacity=10):
        return ExamConstraint.objects.create(
            course=course,
            submitted_by=submitted_by or course.owner,
            exam_period="Week9-Test",
            min_capacity=min_capacity,
            status=ExamConstraint.Status.QUEUED_FOR_SOLVE,
        )


class RunSolverHardConstraintTests(SolverTestBase):
    """H1 (one event per room/slot), H2 (capacity), H3-soft (clash
    flagged not dropped), H8 (a locked entry is never moved)."""

    def test_two_courses_different_owners_both_scheduled_no_conflict(self):
        c2 = Course.objects.create(
            department=self.eee, owner=self.faculty_eee, title="Signals", code="EEE202"
        )
        self._constraint(self.course_cse)
        self._constraint(c2)

        run = run_solver("Week9-Test", triggered_by=self.admin)

        self.assertEqual(run.status, SolverRun.Status.COMPLETED)
        self.assertEqual(run.scheduled_count, 2)
        self.assertEqual(run.unsolvable_count, 0)
        self.assertEqual(
            ExamConstraint.objects.filter(status=ExamConstraint.Status.SOLVED_PENDING_PUBLISH).count(), 2
        )
        self.assertEqual(PublishedSchedule.objects.filter(is_locked=False).count(), 2)

    def test_capacity_too_large_for_any_room_is_unsolvable_not_a_crash(self):
        self._constraint(self.course_cse, min_capacity=100_000)

        run = run_solver("Week9-Test", triggered_by=self.admin)

        self.assertEqual(run.scheduled_count, 0)
        self.assertEqual(run.unsolvable_count, 1)
        report = ConflictReport.objects.get(solver_run=run)
        self.assertEqual(report.reason, "Unsolvable before the solver ran")
        self.assertIsNone(report.course_b)
        self.assertEqual(report.course_a, self.course_cse)

    def test_same_owner_forced_into_one_slot_is_flagged_not_silently_dropped(self):
        # Delete slot2 so there is exactly one slot — both of this
        # faculty's courses MUST share it; H3 is soft so both still get
        # scheduled, but the clash is reported.
        self.slot2.delete()
        c2 = Course.objects.create(
            department=self.cse, owner=self.faculty_cse, title="Data Structures", code="CSE202"
        )
        self._constraint(self.course_cse)
        self._constraint(c2)

        run = run_solver("Week9-Test", triggered_by=self.admin)

        self.assertEqual(run.scheduled_count, 2)
        self.assertEqual(run.unsolvable_count, 0)
        self.assertEqual(run.conflict_count, 1)
        report = ConflictReport.objects.get(solver_run=run)
        self.assertEqual(report.reason, "Same instructor/student at the same slot (H3)")
        self.assertTrue(report.suggested_fix_text)
        # H1 still holds: they must not have landed in the same room too.
        rows = list(PublishedSchedule.objects.filter(time_slot=self.slot1))
        self.assertEqual(len(rows), 2)
        self.assertNotEqual(rows[0].room_id, rows[1].room_id)

    def test_shared_enrolled_student_is_also_a_soft_clash(self):
        self.slot2.delete()
        c2 = Course.objects.create(
            department=self.eee, owner=self.faculty_eee, title="Signals", code="EEE202"
        )
        student = User.objects.create_user(username="stu1", password="pw", role="student")
        Enrollment.objects.create(student=student, course=self.course_cse)
        Enrollment.objects.create(student=student, course=c2)
        self._constraint(self.course_cse)
        self._constraint(c2)

        run = run_solver("Week9-Test", triggered_by=self.admin)

        self.assertEqual(run.conflict_count, 1)
        report = ConflictReport.objects.get(solver_run=run)
        self.assertIn(report.course_a, [self.course_cse, c2])
        self.assertIn(report.course_b, [self.course_cse, c2])

    def test_locked_published_entry_is_never_moved_or_reused_by_a_resolve(self):
        self._constraint(self.course_cse)
        run_solver("Week9-Test", triggered_by=self.admin)
        publish_exam_period("Week9-Test", published_by=self.admin)
        locked = PublishedSchedule.objects.get(time_slot__exam_period="Week9-Test")
        self.assertTrue(locked.is_locked)
        locked_cell = (locked.room_id, locked.time_slot_id)

        c2 = Course.objects.create(
            department=self.eee, owner=self.faculty_eee, title="Signals", code="EEE202"
        )
        self._constraint(c2)
        run2 = run_solver("Week9-Test", triggered_by=self.admin)

        locked.refresh_from_db()
        self.assertTrue(locked.is_locked)
        self.assertEqual((locked.room_id, locked.time_slot_id), locked_cell)
        new_draft = PublishedSchedule.objects.get(is_locked=False)
        self.assertNotEqual((new_draft.room_id, new_draft.time_slot_id), locked_cell)
        self.assertEqual(run2.scheduled_count, 1)

    def test_resolve_queues_a_run_solver_audit_log_entry(self):
        self._constraint(self.course_cse)
        run = run_solver("Week9-Test", triggered_by=self.admin)
        self.assertTrue(
            AuditLog.objects.filter(action="scheduler.run_solver", target_id=str(run.pk)).exists()
        )


class AdminConflictSolverViewTests(SolverTestBase):
    def test_non_admin_rejected(self):
        self._constraint(self.course_cse)
        self.client.login(username="fac_cse", password="pw")
        resp = self.client.get(reverse("scheduler:admin_conflict_solver"))
        self.assertEqual(resp.status_code, 403)

    def test_admin_can_run_solver_from_the_view(self):
        self._constraint(self.course_cse)
        self.client.login(username="admin1", password="pw")
        resp = self.client.post(
            reverse("scheduler:admin_conflict_solver"), {"exam_period": "Week9-Test"}
        )
        self.assertRedirects(resp, reverse("scheduler:admin_conflict_solver"))
        self.assertEqual(SolverRun.objects.filter(exam_period="Week9-Test").count(), 1)

    def test_admin_can_resolve_a_conflict(self):
        self.slot2.delete()
        c2 = Course.objects.create(
            department=self.cse, owner=self.faculty_cse, title="Data Structures", code="CSE202"
        )
        self._constraint(self.course_cse)
        self._constraint(c2)
        run_solver("Week9-Test", triggered_by=self.admin)
        report = ConflictReport.objects.get()

        self.client.login(username="admin1", password="pw")
        resp = self.client.post(
            reverse("scheduler:admin_conflict_resolve", args=[report.pk]),
            {"resolution_action": "manual"},
        )
        self.assertRedirects(resp, reverse("scheduler:admin_conflict_solver"))
        report.refresh_from_db()
        self.assertTrue(report.resolved)
        self.assertEqual(report.resolution_action, "manual")

    def test_admin_sees_solver_explanations_and_resolved_conflict_history(self):
        run = SolverRun.objects.create(
            run_id="DEMO-SNAPSHOT-TEST",
            exam_period="DEMO-HISTORY-TEST",
            triggered_by=self.admin,
            status=SolverRun.Status.COMPLETED,
            summary="DEMO SNAPSHOT: moving the exam removed the instructor clash.",
        )
        ConflictReport.objects.create(
            run_id=run.run_id,
            solver_run=run,
            course_a=self.course_cse,
            course_b=self.course_eee,
            reason="Same instructor and time slot",
            suggested_fix_text="DEMO DATA: move EEE201 to another slot.",
            resolved=True,
            resolution_action="manual",
        )
        self.client.login(username="admin1", password="pw")

        response = self.client.get(reverse("scheduler:admin_conflict_solver"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Demo solver snapshots")
        self.assertContains(response, run.summary)
        self.assertContains(response, "Resolved conflict history")
        self.assertContains(response, "DEMO DATA: move EEE201 to another slot.")

    def test_admin_conflict_page_renders_catalog_course_conflicts(self):
        school = CourseSchool.objects.create(title="Demo Catalog")
        department = CourseDepartment.objects.create(school=school, code="DME")
        first = CourseCatalogEntry.objects.create(
            department=department,
            course_id="DME101",
            cooffered_with="",
            credit_hour=3,
            course_name="Demo Course One",
            prerequisite_course="",
            credit=3,
        )
        second = CourseCatalogEntry.objects.create(
            department=department,
            course_id="DME102",
            cooffered_with="",
            credit_hour=3,
            course_name="Demo Course Two",
            prerequisite_course="",
            credit=3,
        )
        ConflictReport.objects.create(
            run_id="DEMO-SNAPSHOT-OPEN-TEST",
            catalog_course_a=first,
            catalog_course_b=second,
            reason="Same instructor and time slot",
            suggested_fix_text="DEMO DATA: move one course to a different slot.",
        )
        self.client.login(username="admin1", password="pw")

        response = self.client.get(reverse("scheduler:admin_conflict_solver"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "DME101")
        self.assertContains(response, "DME102")


class AdminPublishedScheduleViewTests(SolverTestBase):
    def test_non_admin_rejected(self):
        self.client.login(username="fac_cse", password="pw")
        resp = self.client.get(reverse("scheduler:admin_published_schedule"))
        self.assertEqual(resp.status_code, 403)

    def test_publish_locks_drafts_and_advances_constraint_status(self):
        constraint = self._constraint(self.course_cse)
        run_solver("Week9-Test", triggered_by=self.admin)
        self.assertEqual(
            PublishedSchedule.objects.get(source_constraint=constraint).is_locked, False
        )

        self.client.login(username="admin1", password="pw")
        resp = self.client.post(
            reverse("scheduler:admin_published_schedule"), {"exam_period": "Week9-Test"}
        )
        self.assertRedirects(resp, reverse("scheduler:admin_published_schedule"))

        constraint.refresh_from_db()
        self.assertEqual(constraint.status, ExamConstraint.Status.SCHEDULED)
        entry = PublishedSchedule.objects.get(source_constraint=constraint)
        self.assertTrue(entry.is_locked)
        self.assertEqual(entry.published_by, self.admin)
        self.assertIsNotNone(entry.published_at)
        self.assertTrue(
            AuditLog.objects.filter(action="scheduler.publish_exam_period").exists()
        )

    def test_publishing_with_nothing_to_publish_does_not_error(self):
        self.client.login(username="admin1", password="pw")
        resp = self.client.post(
            reverse("scheduler:admin_published_schedule"), {"exam_period": "No-Such-Period"}
        )
        self.assertRedirects(resp, reverse("scheduler:admin_published_schedule"))


class MyPublishedScheduleViewTests(SolverTestBase):
    """#78 (Week 10) — the role-scoped, read-only screen the
    notifications.signals.schedule_published link actually points a
    Faculty/Student recipient at (AdminPublishedScheduleView is
    admin-only and would 403 them)."""

    def setUp(self):
        super().setUp()
        self.student = User.objects.create_user(
            username="stu1", password="pw", role="student", department=self.cse
        )
        self.other_student = User.objects.create_user(
            username="stu2", password="pw", role="student", department=self.cse
        )
        Enrollment.objects.create(student=self.student, course=self.course_cse)
        self._constraint(self.course_cse)
        run_solver("Week9-Test", triggered_by=self.admin)
        publish_exam_period("Week9-Test", published_by=self.admin)

    def test_login_required(self):
        resp = self.client.get(reverse("scheduler:my_schedule"))
        self.assertEqual(resp.status_code, 302)

    def test_faculty_sees_own_course_entry(self):
        self.client.login(username="fac_cse", password="pw")
        resp = self.client.get(reverse("scheduler:my_schedule"))
        self.assertContains(resp, "CSE327")

    def test_faculty_does_not_see_other_departments_entry(self):
        self.client.login(username="fac_eee", password="pw")
        resp = self.client.get(reverse("scheduler:my_schedule"))
        self.assertNotContains(resp, "CSE327")

    def test_enrolled_student_sees_entry(self):
        self.client.login(username="stu1", password="pw")
        resp = self.client.get(reverse("scheduler:my_schedule"))
        self.assertContains(resp, "CSE327")

    def test_unenrolled_student_does_not_see_entry(self):
        self.client.login(username="stu2", password="pw")
        resp = self.client.get(reverse("scheduler:my_schedule"))
        self.assertNotContains(resp, "CSE327")

    def test_admin_sees_every_locked_entry(self):
        self.client.login(username="admin1", password="pw")
        resp = self.client.get(reverse("scheduler:my_schedule"))
        self.assertContains(resp, "CSE327")

    def test_only_locked_entries_show_never_drafts(self):
        c2 = Course.objects.create(
            department=self.eee, owner=self.faculty_eee, title="Signals", code="EEE202"
        )
        self._constraint(c2)
        run_solver("Week9-Test", triggered_by=self.admin)
        # EEE202 is now a fresh draft (is_locked=False) — never published.
        self.client.login(username="admin1", password="pw")
        resp = self.client.get(reverse("scheduler:my_schedule"))
        self.assertContains(resp, "CSE327")
        self.assertNotContains(resp, "EEE202")
