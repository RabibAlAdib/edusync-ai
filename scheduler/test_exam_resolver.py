"""
Tests for the Exam & Classroom Conflict Resolver.

Part 1 tests the pure finder (no database) one rule at a time.
Part 2 builds a tiny university in the test database and runs the whole
flow: submit, agent approve, validator, bookings, conflict checker, pages.

Dates used: 2026-12-06 is a Sunday.
    ST = Sun 6, Tue 8     MW = Mon 7, Wed 9     AR = Thu 10, Sat 12
"""

from __future__ import annotations

import datetime as dt

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from accounts.models import Department
from courses.models import CourseCatalogEntry, CourseDepartment, CourseSchool
from notifications.models import Notification
from university_data.models import (
    FacultyCourseAssignment,
    UniversityAcademicCalendarEvent,
    UniversityDepartment,
    UniversityFaculty,
    UniversityOffering,
    UniversityProgram,
    UniversityRoom,
    UniversityScheduleTiming,
    UniversitySection,
    UniversityStudent,
    UniversityStudentEnrollment,
)

from . import exam_requests
from .conflict_checker import free_room_matrix, free_rooms_at, timetable_conflicts
from .exam_models import ExamBooking, ExamRoomRequest
from .examfinder import FinderInput, RoomInfo, allocate_rooms, find_exam_slots
from .models import ExamConstraint, SchedulingAgentAssignment
from .timeslots import REGULAR_EXAM_SLOTS, pattern_of
from .validator import validate_all_bookings, validate_placement

D = dt.date
User = get_user_model()


# ----------------------------------------------------------------------
# Part 1: the pure finder
# ----------------------------------------------------------------------


def _rooms():
    return [
        RoomInfo("R30", "BC", 1, "Classroom", 30),
        RoomInfo("R50", "BC", 1, "Classroom", 50),
        RoomInfo("R80", "C", 2, "Classroom", 80),
    ]


def _input(**kw):
    base = dict(
        students={f"s{i}" for i in range(20)},
        window_start=D(2026, 12, 6),
        window_end=D(2026, 12, 12),
        rooms=_rooms(),
    )
    base.update(kw)
    return FinderInput(**base)


def _everyone_busy(students, patterns, slots):
    return {s: {(p, sl) for p in patterns for sl in slots} for s in students}


class AllocateRoomsTests(SimpleTestCase):
    def test_best_fit_picks_smallest_room_that_fits(self):
        plan = allocate_rooms(20, _rooms())
        self.assertEqual([(r.room_no, n) for r, n in plan], [("R30", 20)])

    def test_prefers_home_building_when_equal(self):
        rooms = [RoomInfo("A", "C", 1, "Classroom", 40), RoomInfo("B", "BC", 1, "Classroom", 40)]
        plan = allocate_rooms(30, rooms, home_building="BC")
        self.assertEqual(plan[0][0].room_no, "B")

    def test_combines_rooms_when_none_is_big_enough(self):
        plan = allocate_rooms(120, _rooms())
        self.assertEqual(sum(n for _, n in plan), 120)
        self.assertGreater(len(plan), 1)

    def test_returns_none_when_rooms_together_are_too_small(self):
        self.assertIsNone(allocate_rooms(500, _rooms()))


class FinderRuleTests(SimpleTestCase):
    def test_finds_first_slot_on_a_regular_day(self):
        result = find_exam_slots(_input())
        best = result.best
        self.assertEqual((best.exam_date, best.slot, best.phase), (D(2026, 12, 6), "S1", "regular"))

    def test_skips_slot_when_a_student_has_a_class(self):
        busy = {"s0": {("ST", "S1"), ("MW", "S1")}}
        best = find_exam_slots(_input(student_class_slots=busy)).best
        self.assertEqual(best.slot, "S2")

    def test_skips_slot_when_a_student_has_another_exam(self):
        clash = {(D(2026, 12, 6), "S1"): {"s3"}}
        best = find_exam_slots(_input(student_exam_slots=clash)).best
        self.assertNotEqual((best.exam_date, best.slot), (D(2026, 12, 6), "S1"))
        # Monday S1 is still fine, so the next candidate is Sunday S2.
        self.assertEqual((best.exam_date, best.slot), (D(2026, 12, 6), "S2"))

    def test_exam_of_students_outside_the_course_does_not_block(self):
        clash = {(D(2026, 12, 6), "S1"): {"someone-else"}}
        best = find_exam_slots(_input(student_exam_slots=clash)).best
        self.assertEqual((best.exam_date, best.slot), (D(2026, 12, 6), "S1"))

    def test_skips_slot_when_faculty_is_teaching(self):
        best = find_exam_slots(_input(faculty_class_slots={("ST", "S1"), ("MW", "S1")})).best
        self.assertEqual(best.slot, "S2")

    def test_falls_back_to_ar_s1_s2_only_when_st_mw_is_full(self):
        students = {f"s{i}" for i in range(20)}
        busy = _everyone_busy(students, ["ST", "MW"], REGULAR_EXAM_SLOTS)
        result = find_exam_slots(_input(students=students, student_class_slots=busy))
        best = result.best
        self.assertEqual(best.phase, "reserved")
        self.assertEqual(best.pattern, "AR")
        self.assertIn(best.slot, ("S1", "S2"))
        self.assertEqual(best.exam_date, D(2026, 12, 10))

    def test_ar_is_not_used_when_a_regular_slot_exists(self):
        busy = _everyone_busy({f"s{i}" for i in range(20)}, ["ST", "MW"], REGULAR_EXAM_SLOTS[:5])
        result = find_exam_slots(_input(student_class_slots=busy))
        self.assertTrue(all(o.phase == "regular" for o in result.options))
        self.assertEqual(result.best.slot, "S6")

    def test_ar_s3_and_later_are_never_proposed(self):
        students = {f"s{i}" for i in range(20)}
        busy = _everyone_busy(students, ["ST", "MW"], REGULAR_EXAM_SLOTS)
        # AR has no class at all, yet only the reserved slots S1 and S2 may be offered.
        result = find_exam_slots(_input(students=students, student_class_slots=busy, max_options=50))
        self.assertTrue(result.options)
        self.assertEqual({o.slot for o in result.options}, {"S1", "S2"})
        self.assertEqual({o.pattern for o in result.options}, {"AR"})

    def test_holiday_dates_are_skipped(self):
        best = find_exam_slots(_input(blocked_dates={D(2026, 12, 6)})).best
        self.assertEqual(best.exam_date, D(2026, 12, 7))

    def test_friday_is_never_used(self):
        data = _input(window_start=D(2026, 12, 11), window_end=D(2026, 12, 11))
        self.assertEqual(pattern_of(D(2026, 12, 11)), None)
        self.assertIsNone(find_exam_slots(data).best)

    def test_room_already_in_class_is_not_used(self):
        usage = {"R30": {("ST", "S1")}}
        best = find_exam_slots(_input(room_class_slots=usage)).best
        self.assertEqual(best.rooms[0][0].room_no, "R50")

    def test_room_already_booked_for_an_exam_is_not_used(self):
        booked = {("R30", D(2026, 12, 6), "S1")}
        best = find_exam_slots(_input(room_exam_slots=booked)).best
        self.assertEqual(best.rooms[0][0].room_no, "R50")

    def test_wrong_room_type_is_not_used(self):
        rooms = [RoomInfo("LAB", "BC", 4, "Computer Lab", 45)]
        self.assertIsNone(find_exam_slots(_input(rooms=rooms)).best)
        self.assertIsNotNone(find_exam_slots(_input(rooms=rooms, needed_room_type="Computer Lab")).best)

    def test_no_room_big_enough_gives_no_option_and_explains(self):
        students = {f"s{i}" for i in range(400)}
        result = find_exam_slots(_input(students=students))
        self.assertIsNone(result.best)
        self.assertIn("no free room is big enough", result.explain())

    def test_near_miss_reports_the_closest_slot(self):
        students = {f"s{i}" for i in range(20)}
        busy = _everyone_busy(students, ["ST", "MW", "AR"], REGULAR_EXAM_SLOTS)
        busy["s0"] = set()  # s0 is free everywhere, so every slot is blocked for 19 students
        result = find_exam_slots(_input(students=students, student_class_slots=busy))
        self.assertIsNone(result.best)
        self.assertEqual(result.near_miss["blocked_students"], 19)
        self.assertIn("Closest was", result.explain())

    def test_options_are_limited_and_earliest_first(self):
        result = find_exam_slots(_input(max_options=4))
        self.assertEqual(len(result.options), 4)
        keys = [(o.exam_date, o.slot) for o in result.options]
        self.assertEqual(keys, sorted(keys))


# ----------------------------------------------------------------------
# Part 2: a tiny university in the database
# ----------------------------------------------------------------------


class UniversityFixture(TestCase):
    """
    CSE101: students s1,s2,s3 (teacher T1, room C101, ST S1)
    CSE102: students s3,s4    (teacher T2, room C102, MW S1)
    Rooms: C101 (30), C102 (30), C103 (4), L1 (Computer Lab, 30)
    """

    @classmethod
    def setUpTestData(cls):
        cls.school = CourseSchool.objects.create(title="SETS")
        cls.cdept = CourseDepartment.objects.create(school=cls.school, code="CSE")
        cls.udept = UniversityDepartment.objects.create(
            code="CSE", name="Computer Science", school=cls.school
        )
        cls.acc_dept = Department.objects.create(name="Computer Science", code="CSE")
        cls.program = UniversityProgram.objects.create(
            program_code="BSCSE",
            name="BSc CSE",
            department=cls.udept,
            school=cls.school,
            cohorts=1,
            student_count=4,
            plan_semesters=8,
            plan_credits=130,
        )
        cls.rooms = {
            code: UniversityRoom.objects.create(
                room_no=code, building_no="BC", floor_no=1, room_type=rtype, capacity=cap, origin="test"
            )
            for code, rtype, cap in [
                ("C101", "Classroom", 30),
                ("C102", "Classroom", 30),
                ("C103", "Classroom", 4),
                ("L1", "Computer Lab", 30),
            ]
        }
        cls.admin = User.objects.create_user("admin1", password="pw", role="admin")
        cls.fac_user = User.objects.create_user(
            "fac1", password="pw", role="faculty", department=cls.acc_dept
        )
        cls.fac2_user = User.objects.create_user(
            "fac2", password="pw", role="faculty", department=cls.acc_dept
        )
        cls.agent_user = User.objects.create_user(
            "agent1", password="pw", role="faculty", department=cls.acc_dept
        )
        cls.student_user = User.objects.create_user("stu1", password="pw", role="student")
        SchedulingAgentAssignment.objects.create(
            department=cls.acc_dept, agent=cls.agent_user, assigned_by=cls.admin
        )

        cls.t1 = cls._faculty("T1", cls.fac_user)
        cls.t2 = cls._faculty("T2", cls.fac2_user)
        cls.c101 = cls._course("CSE101", "Intro to Programming")
        cls.c102 = cls._course("CSE102", "Data Structures")
        cls.o101 = cls._offering(cls.c101)
        cls.o102 = cls._offering(cls.c102)
        cls._section(cls.o101, cls.c101, cls.t1, "C101", "ST", "S1", 3)
        cls._section(cls.o102, cls.c102, cls.t2, "C102", "MW", "S1", 2)

        cls.students = {}
        for sid in ("s1", "s2", "s3", "s4"):
            user = (
                cls.student_user
                if sid == "s1"
                else User.objects.create_user(f"user_{sid}", password="pw", role="student")
            )
            cls.students[sid] = cls._student(sid, user)
        for sid in ("s1", "s2", "s3"):
            cls._enroll(sid, cls.o101, cls.c101, cls.t1, "C101", "ST", "S1")
        for sid in ("s3", "s4"):
            cls._enroll(sid, cls.o102, cls.c102, cls.t2, "C102", "MW", "S1")

    # --- builders -------------------------------------------------------
    @classmethod
    def _faculty(cls, fid, user):
        return UniversityFaculty.objects.create(
            faculty_id=fid,
            user=user,
            school=cls.school,
            name=f"Teacher {fid}",
            designation="Lecturer",
            room_no="F1",
            email=f"{fid}@x.edu",
            department=cls.udept,
            origin="test",
        )

    @classmethod
    def _course(cls, code, name):
        return CourseCatalogEntry.objects.create(
            department=cls.cdept,
            course_id=code,
            cooffered_with="",
            credit_hour=3,
            course_name=name,
            prerequisite_course="",
            credit=3,
        )

    @classmethod
    def _offering(cls, course):
        return UniversityOffering.objects.create(
            offered_course_id=f"2026-3-{course.course_id}",
            course=course,
            year=2026,
            semester_no=3,
            semester_name="Autumn",
            term="Autumn 2026",
            section_count=1,
            total_enrolled=0,
        )

    @classmethod
    def _section(cls, offering, course, faculty, room, pattern, slot, count):
        from .timeslots import SLOT_TIMES

        start, end = SLOT_TIMES[slot]
        UniversitySection.objects.create(
            offered_course=offering,
            section_no=1,
            course_name=course.course_name,
            course=course,
            faculty=faculty,
            room_id=room,
            course_type="Theory",
            credit=3,
            student_count=count,
            section_capacity=30,
            seats_available=30 - count,
        )
        UniversityScheduleTiming.objects.create(
            offered_course=offering,
            section_no=1,
            date=D(2026, 9, 20),
            time=start,
            day=pattern,
            course=course,
            faculty=faculty,
            total_student=count,
            room_id=room,
            end_time=end,
            slot=slot,
            weekdays=pattern,
        )

    @classmethod
    def _student(cls, sid, user):
        return UniversityStudent.objects.create(
            student_id=sid,
            user=user,
            name=f"Student {sid}",
            department=cls.udept,
            school=cls.school,
            completed_credit=0,
            joining_date=D(2026, 9, 1),
            advisor_faculty=cls.t1,
            cgpa=None,
            semester_count=1,
            year=1,
            program=cls.program,
            current_term="Autumn 2026",
            current_credit=6,
            admission_term="Autumn 2026",
        )

    @classmethod
    def _enroll(cls, sid, offering, course, faculty, room, pattern, slot):
        from .timeslots import SLOT_TIMES

        start, end = SLOT_TIMES[slot]
        UniversityStudentEnrollment.objects.create(
            student_id=sid,
            offered_course=offering,
            course=course,
            section_no=1,
            day=pattern,
            slot=slot,
            time=start,
            end_time=end,
            room_id=room,
            faculty=faculty,
        )

    def fill_student_week(self, sids, patterns, slots, room="C103"):
        """Give each student a (dummy) class in every pattern+slot, so those slots are not common-free."""
        from .timeslots import SLOT_TIMES

        extra, _ = CourseCatalogEntry.objects.get_or_create(
            course_id="DUM900",
            defaults=dict(
                department=self.cdept, cooffered_with="", credit_hour=3, course_name="Dummy",
                prerequisite_course="", credit=3,
            ),
        )
        for p in patterns:
            for sl in slots:
                off, _ = UniversityOffering.objects.get_or_create(
                    offered_course_id=f"2026-3-DUM900{p}{sl}",
                    defaults=dict(
                        course=extra, year=2026, semester_no=3, semester_name="Autumn",
                        term="Autumn 2026", section_count=1, total_enrolled=0,
                    ),
                )
                start, end = SLOT_TIMES[sl]
                for sid in sids:
                    UniversityStudentEnrollment.objects.get_or_create(
                        student_id=sid,
                        offered_course=off,
                        defaults=dict(
                            course=extra, section_no=1, day=p, slot=sl, time=start, end_time=end,
                            room_id=room, faculty=self.t2,
                        ),
                    )


WINDOW = (D(2026, 12, 6), D(2026, 12, 12))


class ExamRequestFlowTests(UniversityFixture):
    def submit(self, offering=None, sections=None, user=None):
        return exam_requests.submit_request(
            user or self.fac_user,
            offering or self.o101,
            sections or [],
            ExamRoomRequest.ExamType.MIDTERM,
            *WINDOW,
        )

    def test_checker_picks_a_common_free_slot_and_best_fit_room(self):
        req = self.submit()
        self.assertEqual(req.status, ExamRoomRequest.Status.SUBMITTED)
        self.assertEqual(req.student_count, 3)
        # ST S1 is the students' own class and teacher T1's class, so S2 on Sunday is first.
        self.assertEqual((req.exam_date, req.slot), (D(2026, 12, 6), "S2"))
        best = req.suggestion[0]
        # 3 students: C103 (4 seats) is the smallest room that fits.
        self.assertEqual([r["room_no"] for r in best["rooms"]], ["C103"])
        self.assertEqual(req.phase, "regular")

    def test_lab_room_is_not_offered_for_a_theory_course(self):
        req = self.submit()
        for option in req.suggestion:
            self.assertNotIn("L1", [r["room_no"] for r in option["rooms"]])

    def test_falls_back_to_ar_when_regular_days_are_full(self):
        self.fill_student_week(["s1", "s2", "s3"], ["ST", "MW"], REGULAR_EXAM_SLOTS)
        req = self.submit()
        self.assertEqual(req.phase, "reserved")
        self.assertEqual(req.exam_date.weekday() in (3, 5), True)  # Thursday or Saturday
        self.assertIn(req.slot, ("S1", "S2"))

    def test_no_slot_is_reported_with_a_reason(self):
        self.fill_student_week(["s1"], ["ST", "MW", "AR"], REGULAR_EXAM_SLOTS)
        req = self.submit()
        self.assertEqual(req.status, ExamRoomRequest.Status.NO_SLOT)
        self.assertIn("No free slot", req.checker_note)

    def test_section_filter_limits_the_students(self):
        req = self.submit(sections=[1])
        self.assertEqual(req.student_count, 3)

    def test_agent_approval_books_rooms_and_notifies(self):
        req = self.submit()
        with self.captureOnCommitCallbacks(execute=True):
            outcome = exam_requests.approve_request(req.pk, self.agent_user)
        self.assertTrue(outcome.ok, outcome.message)
        req.refresh_from_db()
        self.assertEqual(req.status, ExamRoomRequest.Status.APPROVED)
        self.assertEqual(req.bookings.count(), 1)
        self.assertEqual(req.reviewed_by, self.agent_user)
        # faculty + 3 enrolled students are told
        self.assertEqual(Notification.objects.filter(category="exam_room").count(), 4)

    def test_two_exams_for_a_shared_student_never_share_a_slot(self):
        first = self.submit()  # CSE101: s1 s2 s3
        exam_requests.approve_request(first.pk, self.agent_user)
        second = self.submit(offering=self.o102, user=self.fac2_user)  # CSE102: s3 s4
        self.assertEqual(second.status, ExamRoomRequest.Status.SUBMITTED)
        first.refresh_from_db()
        # s3 sits both exams, so the two must differ in date or slot.
        self.assertNotEqual((first.exam_date, first.slot), (second.exam_date, second.slot))

    def test_two_exams_with_no_shared_student_may_share_a_slot_but_not_a_room(self):
        self.fill_student_week(["s4"], ["ST", "MW"], REGULAR_EXAM_SLOTS)
        other = self._course("CSE200", "Other")
        off = self._offering(other)
        self._section(off, other, self.t2, "C102", "AR", "S3", 1)
        self._enroll("s4", off, other, self.t2, "C102", "AR", "S3")
        a = self.submit()
        exam_requests.approve_request(a.pk, self.agent_user)
        b = self.submit(offering=off, user=self.fac2_user)
        exam_requests.approve_request(b.pk, self.agent_user)
        a.refresh_from_db()
        b.refresh_from_db()
        self.assertEqual(b.status, ExamRoomRequest.Status.APPROVED)
        if (a.exam_date, a.slot) == (b.exam_date, b.slot):
            rooms_a = set(a.bookings.values_list("room_id", flat=True))
            rooms_b = set(b.bookings.values_list("room_id", flat=True))
            self.assertFalse(rooms_a & rooms_b)

    def test_approving_twice_is_refused(self):
        req = self.submit()
        exam_requests.approve_request(req.pk, self.agent_user)
        again = exam_requests.approve_request(req.pk, self.agent_user)
        self.assertFalse(again.ok)

    def test_database_refuses_a_double_booked_room(self):
        req = self.submit()
        exam_requests.approve_request(req.pk, self.agent_user)
        booking = req.bookings.first()
        other = ExamRoomRequest.objects.create(
            requested_by=self.fac2_user, offering=self.o102, window_start=WINDOW[0], window_end=WINDOW[1]
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            ExamBooking.objects.create(
                request=other, room=booking.room, exam_date=booking.exam_date, slot=booking.slot, seats=1
            )

    def test_return_request_stores_the_note_and_notifies(self):
        req = self.submit()
        with self.captureOnCommitCallbacks(execute=True):
            exam_requests.return_request(req, self.agent_user, "Please use a later window.")
        req.refresh_from_db()
        self.assertEqual(req.status, ExamRoomRequest.Status.RETURNED)
        note = Notification.objects.get(category="exam_room")
        self.assertIn("Please use a later window.", note.message)

    def test_cancel_releases_the_rooms(self):
        req = self.submit()
        exam_requests.approve_request(req.pk, self.agent_user)
        exam_requests.cancel_request(req)
        self.assertEqual(ExamBooking.objects.count(), 0)

    def test_holiday_dates_are_skipped_by_the_checker(self):
        UniversityAcademicCalendarEvent.objects.create(
            source_row_number=1,
            event="Test holiday (no classes)",
            start_date=D(2026, 12, 6),
            end_date=D(2026, 12, 6),
        )
        req = self.submit()
        self.assertNotEqual(req.exam_date, D(2026, 12, 6))


class ValidatorTests(UniversityFixture):
    def check(self, exam_date, slot, rooms, offering="2026-3-CSE101"):
        return validate_placement(offering, [], exam_date, slot, rooms)

    def rules(self, problems):
        return {p.rule for p in problems}

    def test_clean_placement_has_no_violation(self):
        self.assertEqual(self.check(D(2026, 12, 6), "S2", [("C103", 3)]), [])

    def test_h1_room_with_a_regular_class(self):
        problems = self.check(D(2026, 12, 6), "S2", [("C101", 3)])  # C101 has ST S1, not S2 ...
        self.assertEqual(problems, [])
        problems = self.check(D(2026, 12, 6), "S1", [("C101", 3)])  # ... but it does at S1
        self.assertIn("H1", self.rules(problems))

    def test_h1_room_booked_for_another_exam(self):
        req = ExamRoomRequest.objects.create(
            requested_by=self.fac2_user,
            offering=self.o102,
            window_start=WINDOW[0],
            window_end=WINDOW[1],
            status=ExamRoomRequest.Status.APPROVED,
            exam_date=D(2026, 12, 6),
            slot="S2",
        )
        ExamBooking.objects.create(request=req, room_id="C103", exam_date=D(2026, 12, 6), slot="S2", seats=2)
        self.assertIn("H1", self.rules(self.check(D(2026, 12, 6), "S2", [("C103", 3)])))

    def test_h2_capacity(self):
        self.assertIn(
            "H2",
            self.rules(self.check(D(2026, 12, 6), "S2", [("C103", 3), ("C102", 0)][:1] and [("C103", 5)])),
        )
        self.assertIn("H2", self.rules(self.check(D(2026, 12, 6), "S2", [("C103", 2)])))  # seats < students

    def test_h3_student_has_class(self):
        self.assertIn("H3", self.rules(self.check(D(2026, 12, 6), "S1", [("C103", 3)])))

    def test_h3_student_has_another_exam(self):
        req = ExamRoomRequest.objects.create(
            requested_by=self.fac2_user,
            offering=self.o102,
            window_start=WINDOW[0],
            window_end=WINDOW[1],
            status=ExamRoomRequest.Status.APPROVED,
            exam_date=D(2026, 12, 6),
            slot="S3",
        )
        ExamBooking.objects.create(request=req, room_id="C102", exam_date=D(2026, 12, 6), slot="S3", seats=2)
        problems = self.check(D(2026, 12, 6), "S3", [("C103", 3)])
        self.assertIn("H3", self.rules(problems))  # s3 is in both courses

    def test_h4_teacher_is_teaching(self):
        # T1 teaches CSE101 at ST S1; s-students are free of other classes at MW S1
        # so build a case where only the teacher is busy.
        other = self._course("CSE300", "Other")
        off = self._offering(other)
        self._section(off, other, self.t1, "C102", "MW", "S3", 1)
        problems = self.check(D(2026, 12, 7), "S3", [("C103", 3)])
        self.assertIn("H4", self.rules(problems))

    def test_h5_wrong_room_type(self):
        self.assertIn("H5", self.rules(self.check(D(2026, 12, 6), "S2", [("L1", 3)])))

    def test_h6_holiday_friday_and_slot_policy(self):
        UniversityAcademicCalendarEvent.objects.create(
            source_row_number=1, event="Big holiday", start_date=D(2026, 12, 8), end_date=D(2026, 12, 8)
        )
        self.assertIn("H6", self.rules(self.check(D(2026, 12, 8), "S2", [("C103", 3)])))
        self.assertIn("H6", self.rules(self.check(D(2026, 12, 11), "S2", [("C103", 3)])))  # Friday
        self.assertIn("H6", self.rules(self.check(D(2026, 12, 10), "S3", [("C103", 3)])))  # AR S3

    def test_validate_all_is_clean_after_normal_approvals(self):
        req = exam_requests.submit_request(
            self.fac_user, self.o101, [], ExamRoomRequest.ExamType.FINAL, *WINDOW
        )
        exam_requests.approve_request(req.pk, self.agent_user)
        self.assertEqual(validate_all_bookings(), {})

    def test_validate_all_flags_a_booking_that_was_made_bad_later(self):
        req = exam_requests.submit_request(
            self.fac_user, self.o101, [], ExamRoomRequest.ExamType.FINAL, *WINDOW
        )
        exam_requests.approve_request(req.pk, self.agent_user)
        req.refresh_from_db()
        # Someone adds a class for the same room and slot after the booking.
        other = self._course("CSE301", "Late class")
        off = self._offering(other)
        room = req.bookings.first().room_id
        self._section(off, other, self.t2, room, "ST", req.slot, 1)
        report = validate_all_bookings()
        self.assertIn(req.pk, report)
        self.assertIn("H1", {v.rule for v in report[req.pk]})


class ConflictCheckerTests(UniversityFixture):
    def test_clean_timetable_has_no_conflicts(self):
        conflicts = timetable_conflicts()
        self.assertEqual(sum(group["count"] for group in conflicts.values()), 0)

    def test_detects_room_and_teacher_double_booking(self):
        other = self._course("CSE400", "Clash")
        off = self._offering(other)
        self._section(off, other, self.t1, "C101", "ST", "S1", 1)  # same room, same teacher, same slot
        conflicts = timetable_conflicts()
        self.assertEqual(conflicts["room"]["count"], 1)
        self.assertEqual(conflicts["faculty"]["count"], 1)

    def test_detects_a_student_in_two_classes(self):
        other = self._course("CSE401", "Clash")
        off = self._offering(other)
        self._enroll("s1", off, other, self.t2, "C102", "ST", "S1")
        self.assertEqual(timetable_conflicts()["student"]["count"], 1)

    def test_detects_a_section_bigger_than_its_room(self):
        UniversitySection.objects.filter(offered_course=self.o101).update(student_count=99)
        self.assertEqual(timetable_conflicts()["capacity"]["count"], 1)

    def test_free_rooms_at_respects_classes_exams_and_filters(self):
        sunday = D(2026, 12, 6)
        names = {r.room_no for r in free_rooms_at(sunday, "S1")}
        self.assertNotIn("C101", names)  # class at ST S1
        self.assertIn("C102", names)
        big = {r.room_no for r in free_rooms_at(sunday, "S1", min_capacity=20)}
        self.assertEqual(big, {"C102", "L1"})
        labs = {r.room_no for r in free_rooms_at(sunday, "S1", room_type="Computer Lab")}
        self.assertEqual(labs, {"L1"})

    def test_free_room_matrix_counts_busy_rooms(self):
        matrix = free_room_matrix("Classroom")
        self.assertEqual(matrix["total_rooms"], 3)
        st_row = next(r for r in matrix["rows"] if r["pattern"] == "ST")
        s1 = next(c for c in st_row["cells"] if c["slot"] == "S1")
        self.assertEqual((s1["busy"], s1["free"]), (1, 2))


class PageTests(UniversityFixture):
    def test_faculty_can_request_and_see_the_result(self):
        self.client.force_login(self.fac_user)
        response = self.client.post(
            reverse("scheduler:faculty_exam_request_create"),
            {
                "offering": "2026-3-CSE101",
                "sections": "",
                "exam_type": "midterm",
                "window_start": "2026-12-06",
                "window_end": "2026-12-12",
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "CSE101")
        self.assertContains(response, "Checker report")
        self.assertContains(response, '<details class="request-report" open>', html=False)
        self.assertEqual(ExamRoomRequest.objects.count(), 1)

    def test_faculty_request_page_shows_checker_report_and_candidate_rooms(self):
        req = exam_requests.submit_request(
            self.fac_user, self.o101, [], "midterm", *WINDOW
        )
        self.client.force_login(self.fac_user)

        response = self.client.get(
            reverse("scheduler:faculty_exam_requests"), {"report": req.pk}
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Checker report")
        self.assertContains(response, req.checker_note)
        self.assertContains(response, req.suggestion[0]["rooms"][0]["room_no"])

    def test_faculty_request_page_explains_when_no_slot_is_available(self):
        friday = D(2026, 12, 11)
        req = exam_requests.submit_request(
            self.fac_user, self.o101, [], "midterm", friday, friday
        )
        self.client.force_login(self.fac_user)

        response = self.client.get(
            reverse("scheduler:faculty_exam_requests"), {"report": req.pk}
        )

        self.assertEqual(req.status, ExamRoomRequest.Status.NO_SLOT)
        self.assertContains(response, "No candidate room and slot passed all checker rules")

    def test_request_form_includes_offerings_for_all_assigned_courses(self):
        FacultyCourseAssignment.objects.create(faculty=self.t1, course=self.c102, position=1)
        self.client.force_login(self.fac_user)

        response = self.client.get(reverse("scheduler:faculty_exam_request_create"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'value="{self.o102.offered_course_id}"')

    def test_form_rejects_a_bad_window_and_unknown_section(self):
        self.client.force_login(self.fac_user)
        response = self.client.post(
            reverse("scheduler:faculty_exam_request_create"),
            {
                "offering": "2026-3-CSE101",
                "sections": "9",
                "exam_type": "midterm",
                "window_start": "2026-12-12",
                "window_end": "2026-12-06",
            },
        )
        self.assertContains(response, "no section")
        self.assertContains(response, "latest date")
        self.assertEqual(ExamRoomRequest.objects.count(), 0)

    def test_student_cannot_open_faculty_or_admin_pages(self):
        self.client.force_login(self.student_user)
        for name in (
            "scheduler:faculty_exam_requests",
            "scheduler:admin_free_slots",
            "scheduler:admin_timetable_check",
            "scheduler:agent_exam_requests",
        ):
            self.assertNotEqual(self.client.get(reverse(name)).status_code, 200, name)

    def test_non_agent_faculty_cannot_open_the_agent_page(self):
        self.client.force_login(self.fac2_user)
        self.assertNotEqual(self.client.get(reverse("scheduler:agent_exam_requests")).status_code, 200)

    def test_agent_approves_through_the_page(self):
        req = exam_requests.submit_request(self.fac_user, self.o101, [], "midterm", *WINDOW)
        self.client.force_login(self.agent_user)
        page = self.client.get(reverse("scheduler:agent_exam_requests"))
        self.assertContains(page, "CSE101")
        response = self.client.post(
            reverse("scheduler:agent_exam_approve", args=[req.pk]), {"option": "0"}, follow=True
        )
        self.assertContains(response, "Booked")
        req.refresh_from_db()
        self.assertEqual(req.status, ExamRoomRequest.Status.APPROVED)

    def test_agent_from_another_department_cannot_see_the_request(self):
        req = exam_requests.submit_request(self.fac_user, self.o101, [], "midterm", *WINDOW)
        other_dept = Department.objects.create(name="Law", code="LAW")
        other_agent = User.objects.create_user("agent2", password="pw", role="faculty")
        SchedulingAgentAssignment.objects.create(
            department=other_dept, agent=other_agent, assigned_by=self.admin
        )
        self.client.force_login(other_agent)
        response = self.client.post(reverse("scheduler:agent_exam_approve", args=[req.pk]))
        self.assertEqual(response.status_code, 404)

    def test_agent_queue_shows_the_checker_verdict_for_a_constraint(self):
        ExamConstraint.objects.create(
            catalog_course=self.c101,
            submitted_by=self.fac_user,
            exam_period="2026-Fall-Finals",
            preferred_dates=["2026-12-06", "2026-12-12"],
            min_capacity=3,
        )
        self.client.force_login(self.agent_user)
        response = self.client.get(reverse("scheduler:agent_queue"))
        self.assertContains(response, "Conflict checker")
        self.assertContains(response, "Free slot")

    def test_admin_pages_render(self):
        self.client.force_login(self.admin)
        free = self.client.get(reverse("scheduler:admin_free_slots"), {"date": "2026-12-06", "slot": "S1"})
        self.assertContains(free, "free room")
        check = self.client.get(reverse("scheduler:admin_timetable_check"))
        self.assertContains(check, "Timetable clashes")
        self.assertContains(self.client.get(reverse("scheduler:admin_free_slots")), "Free classrooms")
        self.assertEqual(self.client.get(reverse("scheduler:agent_exam_requests")).status_code, 200)

    def test_student_sees_the_exam_on_my_schedule(self):
        req = exam_requests.submit_request(self.fac_user, self.o101, [], "midterm", *WINDOW)
        exam_requests.approve_request(req.pk, self.agent_user)
        self.client.force_login(self.student_user)
        response = self.client.get(reverse("scheduler:my_schedule"))
        self.assertContains(response, "Exam room bookings")
        self.assertContains(response, "C103")
