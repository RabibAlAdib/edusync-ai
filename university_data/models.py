from django.conf import settings
from django.db import models
from django.db.models import Sum


class UniversityDepartment(models.Model):
    """Department Info sheet; kept separate from course-catalog department pairs."""

    code = models.CharField(max_length=20, primary_key=True)
    name = models.CharField(max_length=150)
    school = models.ForeignKey(
        "courses.CourseSchool", on_delete=models.PROTECT, related_name="dataset_departments"
    )

    class Meta:
        ordering = ["school__title", "code"]

    def __str__(self):
        return f"{self.code} — {self.name}"


class UniversityFaculty(models.Model):
    """Faculty Info sheet and its login account."""

    faculty_id = models.CharField(max_length=20, primary_key=True)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="university_faculty",
    )
    school = models.ForeignKey(
        "courses.CourseSchool", on_delete=models.PROTECT, related_name="dataset_faculty"
    )
    name = models.CharField(max_length=150)
    designation = models.CharField(max_length=100)
    courses_assigned = models.ManyToManyField(
        "courses.CourseCatalogEntry",
        through="FacultyCourseAssignment",
        related_name="assigned_faculty",
        blank=True,
    )
    room_no = models.CharField(max_length=30)
    email = models.EmailField()
    department = models.ForeignKey(
        UniversityDepartment, on_delete=models.PROTECT, related_name="faculty"
    )
    origin = models.CharField(max_length=50)

    class Meta:
        ordering = ["faculty_id"]

    def __str__(self):
        return f"{self.faculty_id} — {self.name}"


class FacultyCourseAssignment(models.Model):
    faculty = models.ForeignKey(UniversityFaculty, on_delete=models.CASCADE, related_name="course_assignments")
    course = models.ForeignKey("courses.CourseCatalogEntry", on_delete=models.PROTECT)
    position = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ["faculty_id", "position"]
        constraints = [
            models.UniqueConstraint(fields=["faculty", "course"], name="unique_faculty_course_assignment"),
            models.UniqueConstraint(fields=["faculty", "position"], name="unique_faculty_course_position"),
        ]


class UniversityRoom(models.Model):
    """Room Info sheet, distinct from the scheduler's operational room inventory."""

    room_no = models.CharField(max_length=30, primary_key=True)
    building_no = models.CharField(max_length=20)
    floor_no = models.PositiveSmallIntegerField()
    room_type = models.CharField(max_length=50)
    capacity = models.PositiveIntegerField()
    origin = models.CharField(max_length=100)

    class Meta:
        ordering = ["building_no", "floor_no", "room_no"]

    def __str__(self):
        return self.room_no


class UniversityProgram(models.Model):
    """Program Info sheet."""

    program_code = models.CharField(max_length=20, primary_key=True)
    name = models.CharField(max_length=200)
    department = models.ForeignKey(
        UniversityDepartment, on_delete=models.PROTECT, related_name="programs"
    )
    school = models.ForeignKey(
        "courses.CourseSchool", on_delete=models.PROTECT, related_name="programs"
    )
    cohorts = models.PositiveSmallIntegerField()
    student_count = models.PositiveIntegerField()
    plan_semesters = models.PositiveSmallIntegerField()
    plan_credits = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ["program_code"]

    def __str__(self):
        return f"{self.program_code} — {self.name}"


class UniversityStudent(models.Model):
    """Student Info sheet and its login account."""

    student_id = models.CharField(max_length=20, primary_key=True)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="university_student",
    )
    name = models.CharField(max_length=150)
    department = models.ForeignKey(
        UniversityDepartment, on_delete=models.PROTECT, related_name="students"
    )
    school = models.ForeignKey(
        "courses.CourseSchool", on_delete=models.PROTECT, related_name="students"
    )
    completed_credit = models.PositiveSmallIntegerField()
    completed_courses = models.ManyToManyField(
        "courses.CourseCatalogEntry",
        through="StudentCompletedCourse",
        related_name="completed_by_students",
        blank=True,
    )
    joining_date = models.DateField()
    advisor_faculty = models.ForeignKey(
        UniversityFaculty, on_delete=models.PROTECT, related_name="advisees"
    )
    cgpa = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    semester_count = models.PositiveSmallIntegerField()
    year = models.PositiveSmallIntegerField()
    current_semester = models.JSONField(default=list, blank=True)
    program = models.ForeignKey(
        UniversityProgram, on_delete=models.PROTECT, related_name="students"
    )
    current_term = models.CharField(max_length=100)
    current_credit = models.PositiveSmallIntegerField()
    admission_term = models.CharField(max_length=100)

    class Meta:
        ordering = ["student_id"]

    def __str__(self):
        return f"{self.student_id} — {self.name}"

    @property
    def calculated_completed_credit(self):
        return self.completed_courses.aggregate(total=Sum("credit"))["total"] or 0


class StudentCompletedCourse(models.Model):
    student = models.ForeignKey(
        UniversityStudent, on_delete=models.CASCADE, related_name="completed_course_links"
    )
    course = models.ForeignKey("courses.CourseCatalogEntry", on_delete=models.PROTECT)
    position = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ["student_id", "position"]
        constraints = [
            models.UniqueConstraint(fields=["student", "course"], name="unique_student_completed_course"),
            models.UniqueConstraint(fields=["student", "position"], name="unique_student_completed_position"),
        ]


class UniversityOffering(models.Model):
    """Offered Course Info sheet."""

    offered_course_id = models.CharField(max_length=40, primary_key=True)
    course = models.ForeignKey(
        "courses.CourseCatalogEntry", on_delete=models.PROTECT, related_name="dataset_offerings"
    )
    year = models.PositiveSmallIntegerField()
    semester_no = models.PositiveSmallIntegerField()
    semester_name = models.CharField(max_length=50)
    term = models.CharField(max_length=100)
    section_count = models.PositiveSmallIntegerField()
    total_enrolled = models.PositiveIntegerField()

    class Meta:
        ordering = ["offered_course_id"]

    def __str__(self):
        return self.offered_course_id


class UniversitySection(models.Model):
    """Enrollment Info sheet; one row per offered course section."""

    offered_course = models.ForeignKey(
        UniversityOffering, on_delete=models.PROTECT, related_name="sections"
    )
    section_no = models.PositiveSmallIntegerField()
    course_name = models.CharField(max_length=255)
    course = models.ForeignKey("courses.CourseCatalogEntry", on_delete=models.PROTECT)
    faculty = models.ForeignKey(UniversityFaculty, on_delete=models.PROTECT, related_name="sections")
    room = models.ForeignKey(UniversityRoom, on_delete=models.PROTECT, related_name="sections")
    course_type = models.CharField(max_length=30)
    credit = models.PositiveSmallIntegerField()
    student_count = models.PositiveSmallIntegerField()
    assigned_students = models.ManyToManyField(
        UniversityStudent,
        through="SectionStudentAssignment",
        related_name="assigned_sections",
        blank=True,
    )
    section_capacity = models.PositiveSmallIntegerField()
    seats_available = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ["offered_course_id", "section_no"]
        constraints = [
            models.UniqueConstraint(
                fields=["offered_course", "section_no"], name="unique_dataset_offering_section"
            )
        ]

    def __str__(self):
        return f"{self.offered_course_id} — Section {self.section_no}"


class SectionStudentAssignment(models.Model):
    section = models.ForeignKey(UniversitySection, on_delete=models.CASCADE, related_name="student_assignments")
    student = models.ForeignKey(UniversityStudent, on_delete=models.PROTECT)
    position = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ["section_id", "position"]
        constraints = [
            models.UniqueConstraint(fields=["section", "student"], name="unique_assigned_student_per_section"),
            models.UniqueConstraint(fields=["section", "position"], name="unique_section_student_position"),
        ]


class UniversityScheduleTiming(models.Model):
    """Schedule Timing sheet; separated from enrollment/section records."""

    offered_course = models.ForeignKey(
        UniversityOffering, on_delete=models.PROTECT, related_name="schedule_timings"
    )
    section_no = models.PositiveSmallIntegerField()
    date = models.DateField()
    time = models.TimeField()
    day = models.CharField(max_length=10)
    course = models.ForeignKey("courses.CourseCatalogEntry", on_delete=models.PROTECT)
    faculty = models.ForeignKey(UniversityFaculty, on_delete=models.PROTECT, related_name="schedule_timings")
    total_student = models.PositiveSmallIntegerField()
    room = models.ForeignKey(UniversityRoom, on_delete=models.PROTECT, related_name="schedule_timings")
    end_time = models.TimeField()
    slot = models.CharField(max_length=10)
    weekdays = models.CharField(max_length=30)

    class Meta:
        ordering = ["date", "time", "offered_course_id", "section_no"]
        constraints = [
            models.UniqueConstraint(
                fields=["offered_course", "section_no"], name="unique_schedule_timing_section"
            )
        ]

    def __str__(self):
        return f"{self.offered_course_id} — Section {self.section_no} — {self.date}"


class UniversityStudentEnrollment(models.Model):
    """Student Enrollment sheet; one row per student and offered course."""

    student = models.ForeignKey(
        UniversityStudent, on_delete=models.PROTECT, related_name="enrollment_records"
    )
    offered_course = models.ForeignKey(
        UniversityOffering, on_delete=models.PROTECT, related_name="student_enrollments"
    )
    course = models.ForeignKey("courses.CourseCatalogEntry", on_delete=models.PROTECT)
    section_no = models.PositiveSmallIntegerField()
    day = models.CharField(max_length=10)
    slot = models.CharField(max_length=10)
    time = models.TimeField()
    end_time = models.TimeField()
    room = models.ForeignKey(UniversityRoom, on_delete=models.PROTECT, related_name="student_enrollments")
    faculty = models.ForeignKey(
        UniversityFaculty, on_delete=models.PROTECT, related_name="student_enrollments"
    )

    class Meta:
        ordering = ["student_id", "offered_course_id"]
        constraints = [
            models.UniqueConstraint(
                fields=["student", "offered_course"], name="unique_dataset_student_offering"
            )
        ]

    def __str__(self):
        return f"{self.student_id} — {self.offered_course_id}"


class UniversityClassSession(models.Model):
    """Class Sessions sheet."""

    offered_course = models.ForeignKey(
        UniversityOffering, on_delete=models.PROTECT, related_name="class_sessions"
    )
    section_no = models.PositiveSmallIntegerField()
    session_no = models.PositiveSmallIntegerField()
    date = models.DateField()
    weekday = models.CharField(max_length=20)
    slot = models.CharField(max_length=10)
    start_time = models.TimeField()
    end_time = models.TimeField()
    room = models.ForeignKey(UniversityRoom, on_delete=models.PROTECT, related_name="class_sessions")
    faculty = models.ForeignKey(UniversityFaculty, on_delete=models.PROTECT, related_name="class_sessions")
    status = models.CharField(max_length=30)

    class Meta:
        ordering = ["date", "offered_course_id", "section_no", "session_no"]
        constraints = [
            models.UniqueConstraint(
                fields=["offered_course", "section_no", "session_no"],
                name="unique_dataset_class_session",
            )
        ]

    def __str__(self):
        return f"{self.offered_course_id} — Section {self.section_no} — Session {self.session_no}"


class UniversityAcademicCalendarEvent(models.Model):
    """Academic Calendar sheet."""

    source_row_number = models.PositiveSmallIntegerField(unique=True)
    event = models.CharField(max_length=200)
    start_date = models.DateField()
    end_date = models.DateField()
    status = models.CharField(max_length=30)
    source_note = models.TextField(blank=True)

    class Meta:
        ordering = ["start_date", "event"]

    def __str__(self):
        return self.event


class UniversityProgramPlanEntry(models.Model):
    """Program Plan sheet; a null course represents an elective slot."""

    source_row_number = models.PositiveSmallIntegerField(unique=True)
    program = models.ForeignKey(UniversityProgram, on_delete=models.PROTECT, related_name="plan_entries")
    semester_no = models.PositiveSmallIntegerField()
    course = models.ForeignKey(
        "courses.CourseCatalogEntry",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="program_plan_entries",
    )
    slot_type = models.CharField(max_length=100)
    credit = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ["program_id", "semester_no", "source_row_number"]

    def __str__(self):
        course = self.course.course_id if self.course_id else self.slot_type
        return f"{self.program_id} — Semester {self.semester_no} — {course}"


class UniversityElectivePoolEntry(models.Model):
    """Elective Pools sheet."""

    pool = models.CharField(max_length=100)
    course = models.ForeignKey(
        "courses.CourseCatalogEntry", on_delete=models.PROTECT, related_name="elective_pool_entries"
    )

    class Meta:
        ordering = ["pool", "course_id"]
        constraints = [
            models.UniqueConstraint(fields=["pool", "course"], name="unique_elective_pool_course")
        ]

    def __str__(self):
        return f"{self.pool} — {self.course_id}"


class UniversityDatasetNote(models.Model):
    """Notes sheet, preserved row by row including its title row."""

    row_number = models.PositiveSmallIntegerField(primary_key=True)
    label = models.TextField()
    value = models.TextField(blank=True)

    class Meta:
        ordering = ["row_number"]

    def __str__(self):
        return self.label
