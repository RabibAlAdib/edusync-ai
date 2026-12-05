"""
scheduler — Routine & Exam Conflict Resolver (Module 2), Week 8 data
model + constraint intake.

Per the Development Implementation Plan's Week 8 scope and the Scheduler
Spec (EduSyncAI_SchedulerConflictResolver_Spec_v1.2): this week defines
every model the module needs, seeds the campus (3 buildings x 9 floors x
150+ rooms), and builds constraint *intake* only. The CP-SAT solve itself,
the conflict report, and publishing (ConflictReport/PublishedSchedule
actually being written to) are Week 9 — those two models exist now with
an honest-empty schema, same "scaffold now, fill in when its week
arrives" pattern this project already used for `evaluation` (Weeks 2-7).

One deliberate deviation from the Spec's literal Section 2.2 wording,
worth stating per Custom Instruction.md's "say so in one line" rule:
the Spec describes Room as holding `building_id` + a plain `floor`
integer directly. The Development Implementation Plan's own Week 8 model
list names Floor as a separate model, which is also the better design —
it gives the "per-floor expandable row" Admin screen a real row to query
("Floor 4 — 6 rooms") without a derived GROUP BY, and it makes a
building/floor pair impossible to go out of sync the way two independent
fields on Room could. Room FKs to Floor; Floor FKs to Building — building
is reached as `room.floor.building`, never duplicated onto Room itself.

Another deliberate simplification: the Spec's "minimum capacity,
defaulted from the course's expected enrollment" assumes a stored
expected-enrollment figure. `courses.Course` has no such field, and
adding one would just be a second, driftable copy of a number the
database already knows — `courses.Enrollment` already counts real
enrolled students. `ExamConstraint.min_capacity` is instead defaulted in
the view/form from `course.enrollments.count()` at submission time,
editable either way — a real number instead of a maintained guess.

The "Scheduling Agent" named throughout (Roles & Responsibilities,
Section 3) is a responsibility assigned to an existing User — almost
always a Faculty member, per the Spec's own "a department's own
representative" framing — not a fourth value on `accounts.User.Role`.
`SchedulingAgentAssignment` is the join: who is the Agent, and for which
department or Faculty member. Access to the Agent's queue screen is
gated on holding an active assignment row, not on `request.user.role`.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.utils import timezone

from accounts.models import Department
from accounts.validators import dataset_upload_validators
from courses.models import Course, CourseCatalogEntry


class Building(models.Model):
    """One of the 3 campus buildings (Jubilee / DMK / BC — Spec §2.1)."""

    code = models.CharField(max_length=10, unique=True, help_text="e.g. JUB, DMK, BC")
    name = models.CharField(max_length=100)

    class Meta:
        ordering = ["code"]

    def __str__(self) -> str:
        return self.name


class Floor(models.Model):
    """One floor of one building. All 3 buildings have 9 floors (Spec §2.1)."""

    building = models.ForeignKey(Building, on_delete=models.CASCADE, related_name="floors")
    floor_number = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ["building__code", "floor_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["building", "floor_number"], name="unique_floor_number_per_building"
            )
        ]

    def __str__(self) -> str:
        return f"{self.building.code} — Floor {self.floor_number}"


class Room(models.Model):
    """One room (Spec §2.2). The unit every scheduling decision ultimately assigns."""

    class RoomType(models.TextChoices):
        STANDARD_CLASSROOM = "standard_classroom", "Standard classroom"
        COMPUTER_LAB = "computer_lab", "Computer lab"
        SPECIALIZED_LAB = "specialized_lab", "Specialized lab"
        LECTURE_HALL = "lecture_hall", "Lecture hall"
        EXAM_HALL = "exam_hall", "Exam hall"

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        UNDER_MAINTENANCE = "under_maintenance", "Under maintenance"
        RETIRED = "retired", "Retired"

    floor = models.ForeignKey(Floor, on_delete=models.CASCADE, related_name="rooms")
    room_number = models.CharField(max_length=20, help_text="e.g. 401")
    capacity = models.PositiveIntegerField()
    department_affinity = models.ForeignKey(
        Department,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="affinity_rooms",
        help_text="The department that most often uses this room. Blank for shared rooms (S1).",
    )
    room_type = models.CharField(max_length=30, choices=RoomType.choices, default=RoomType.STANDARD_CLASSROOM)
    equipment_flags = models.JSONField(
        default=list, blank=True, help_text="e.g. [\"projector\", \"30_pcs\"] (H5 matching)."
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)

    class Meta:
        ordering = ["floor__building__code", "floor__floor_number", "room_number"]
        constraints = [
            models.UniqueConstraint(fields=["floor", "room_number"], name="unique_room_number_per_floor")
        ]

    def __str__(self) -> str:
        return f"{self.floor.building.code}-{self.room_number}"

    @property
    def building(self) -> Building:
        return self.floor.building


class RoomRequest(models.Model):
    class RequestType(models.TextChoices):
        MAKEUP_CLASS = "makeup_class", "Make-up class room"
        EXAM_CLASS = "exam_class", "Exam room"
        LAB_ROOM = "lab_room", "Laboratory room"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending review"
        APPROVED = "approved", "Approved"
        DECLINED = "declined", "Declined"

    faculty = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="room_requests",
        limit_choices_to={"role": "faculty"},
    )
    course = models.ForeignKey(
        Course, on_delete=models.CASCADE, related_name="room_requests", null=True, blank=True
    )
    catalog_course = models.ForeignKey(
        CourseCatalogEntry,
        on_delete=models.CASCADE,
        related_name="room_requests",
        null=True,
        blank=True,
    )
    request_type = models.CharField(max_length=20, choices=RequestType.choices)
    room = models.ForeignKey(Room, on_delete=models.PROTECT, related_name="faculty_requests")
    requested_date = models.DateField()
    start_time = models.TimeField()
    end_time = models.TimeField()
    notes = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(course__isnull=False, catalog_course__isnull=True)
                    | models.Q(course__isnull=True, catalog_course__isnull=False)
                ),
                name="room_request_one_course_source",
            )
        ]

    @property
    def course_code(self) -> str:
        return self.course.code if self.course_id else self.catalog_course.course_id


class TimeSlot(models.Model):
    """
    One schedulable slot within one exam period (Spec §6.1/§11.1 — roughly
    10 slots across an exam week). `slot_index` is the integer the Week 9
    CP-SAT model will use as `start_slot[e]`'s domain value.
    """

    exam_period = models.CharField(max_length=100, help_text="e.g. '2026-Fall-Finals'")
    slot_index = models.PositiveSmallIntegerField()
    date = models.DateField()
    start_time = models.TimeField()
    end_time = models.TimeField()

    class Meta:
        ordering = ["exam_period", "slot_index"]
        constraints = [
            models.UniqueConstraint(
                fields=["exam_period", "slot_index"], name="unique_slot_index_per_exam_period"
            )
        ]

    def __str__(self) -> str:
        return f"{self.exam_period} — {self.date} {self.start_time}–{self.end_time}"


class BlackoutPeriod(models.Model):
    """
    An Admin-marked date (or one specific slot within it) that no exam may
    be placed in — holiday, prayer break, closure (H6). `time_slot` blank
    means the whole date is blacked out for this exam period.
    """

    exam_period = models.CharField(max_length=100)
    date = models.DateField()
    time_slot = models.ForeignKey(
        TimeSlot, on_delete=models.CASCADE, null=True, blank=True, related_name="blackouts"
    )
    reason = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["exam_period", "date"]

    def __str__(self) -> str:
        scope = f" ({self.time_slot})" if self.time_slot else " (whole day)"
        return f"{self.exam_period} — {self.date}{scope}: {self.reason or 'blackout'}"


class ExamConstraint(models.Model):
    """
    One Faculty submission (the Spec's `constraint_submission`, §4). Moves
    through `status` as it's submitted, pre-checked by a Scheduling Agent,
    and (Week 9) solved/scheduled.
    """

    class Status(models.TextChoices):
        PENDING_AGENT_REVIEW = "pending_agent_review", "Pending Scheduling Agent review"
        RETURNED_FOR_CORRECTION = "returned_for_correction", "Returned for correction"
        QUEUED_FOR_SOLVE = "queued_for_solve", "Queued for solve"
        SOLVED_PENDING_PUBLISH = "solved_pending_publish", "Solved — pending publish"
        SCHEDULED = "scheduled", "Scheduled"

    course = models.ForeignKey(
        Course, on_delete=models.CASCADE, related_name="exam_constraints", null=True, blank=True
    )
    catalog_course = models.ForeignKey(
        CourseCatalogEntry,
        on_delete=models.CASCADE,
        related_name="exam_constraints",
        null=True,
        blank=True,
    )
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="submitted_exam_constraints",
        limit_choices_to={"role": "faculty"},
    )

    exam_period = models.CharField(max_length=100)
    preferred_dates = models.JSONField(
        default=list, blank=True, help_text="List of ISO date strings, one or more candidates."
    )
    preferred_time_slot = models.ForeignKey(
        TimeSlot, on_delete=models.SET_NULL, null=True, blank=True, related_name="preferred_by"
    )
    min_capacity = models.PositiveIntegerField(
        help_text="Defaulted from the course's real enrollment count at submission time, editable."
    )
    required_room_type = models.CharField(
        max_length=30, choices=Room.RoomType.choices, blank=True
    )
    preferred_building = models.ForeignKey(
        Building, on_delete=models.SET_NULL, null=True, blank=True, related_name="preferred_by_constraints"
    )

    free_text_notes = models.TextField(
        blank=True, help_text="Faculty's own words; optionally parsed into the structured fields above."
    )
    parsed_from_free_text = models.BooleanField(
        default=False, help_text="True once the structured fields above were AI-parsed and Faculty-confirmed."
    )
    historical_dataset_file = models.FileField(
        upload_to="scheduler/historical_datasets/%Y/%m/",
        null=True,
        blank=True,
        validators=dataset_upload_validators,
    )

    status = models.CharField(max_length=30, choices=Status.choices, default=Status.PENDING_AGENT_REVIEW)
    agent_note = models.TextField(
        blank=True, help_text="Set by the Scheduling Agent when returning this for correction."
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_exam_constraints",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(course__isnull=False, catalog_course__isnull=True)
                    | models.Q(course__isnull=True, catalog_course__isnull=False)
                ),
                name="exam_constraint_one_course_source",
            )
        ]

    def __str__(self) -> str:
        return f"{self.course_code} constraint #{self.pk} ({self.get_status_display()})"

    @property
    def course_entry(self):
        return self.course or self.catalog_course

    @property
    def course_code(self) -> str:
        return self.course.code if self.course_id else self.catalog_course.course_id

    @property
    def course_title(self) -> str:
        return self.course.title if self.course_id else self.catalog_course.course_name

class SchedulingAgentAssignment(models.Model):
    """
    Who pre-checks a department's (or one Faculty member's) submissions
    before they reach the solve queue (Spec §3, FR-054). Not a role on
    `User` — see the module docstring. Kept rather than deleted on
    reassignment (`active=False`) so who held this responsibility when is
    never lost.
    """

    department = models.ForeignKey(
        Department, on_delete=models.CASCADE, null=True, blank=True, related_name="agent_assignments"
    )
    faculty = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="scheduling_agent_assignments_for_me",
        limit_choices_to={"role": "faculty"},
        help_text="Set instead of (or narrower than) department — one Faculty member's own Agent.",
    )
    agent = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="scheduling_agent_for",
        help_text="The user who acts as Scheduling Agent for this department/Faculty member.",
    )
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="scheduling_agent_assignments_made",
        limit_choices_to={"role": "admin"},
    )
    assigned_at = models.DateTimeField(auto_now_add=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-assigned_at"]

    def __str__(self) -> str:
        if self.faculty_id:
            scope = self.faculty.get_username()
        elif self.department_id:
            scope = self.department.code
        else:
            scope = "—"
        return f"{self.agent} for {scope}" + ("" if self.active else " (inactive)")


class SolverRun(models.Model):
    """
    One click of "Run Solver" for one exam period (Week 9). Groups
    everything that one CP-SAT solve produced — how many constraints it
    placed, how many it couldn't even attempt (empty candidate domain —
    caught *before* the solver runs, so one unsatisfiable constraint
    never blocks the rest of the period), and how many of the placements
    it did make carry a soft-constraint conflict worth a human's
    attention (`ConflictReport` rows, below).

    `status` starts RUNNING and is written COMPLETED/FAILED in the same
    request — scheduler.solver.run_solver() runs synchronously, the same
    "a user waiting on a click wants the result now, not a job id to
    poll" call ingestion/tasks.py's docstring already makes for Drive's
    own Sync Now button. A real exam period (a few hundred
    constraints at most) solves in well under the request timeout; Celery
    is the Spec's own escape hatch if that ever stops being true.
    """

    class Status(models.TextChoices):
        RUNNING = "running", "Running"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    run_id = models.CharField(max_length=64, unique=True, db_index=True)
    exam_period = models.CharField(max_length=100)
    triggered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="solver_runs"
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.RUNNING)
    considered_count = models.PositiveIntegerField(
        default=0, help_text="ExamConstraint rows that were queued_for_solve when this run started."
    )
    scheduled_count = models.PositiveIntegerField(
        default=0, help_text="Of those, how many the solver actually placed (drafted into PublishedSchedule)."
    )
    unsolvable_count = models.PositiveIntegerField(
        default=0,
        help_text="Of those, how many had an empty room/slot candidate domain before the solver "
        "even ran (e.g. no active room anywhere meets the required capacity/type).",
    )
    conflict_count = models.PositiveIntegerField(
        default=0, help_text="Soft-constraint clashes (H3) the solver accepted rather than leaving unplaced."
    )
    objective_value = models.FloatField(
        null=True, blank=True, help_text="CP-SAT's weighted soft-penalty total for this run; lower is better."
    )
    summary = models.TextField(blank=True, help_text="Human-readable one-paragraph summary of this run.")
    triggered_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-triggered_at"]

    def __str__(self) -> str:
        return f"Solver run {self.run_id} ({self.exam_period}) — {self.get_status_display()}"


class PublishedSchedule(models.Model):
    """
    One exam placement (Spec §6.3/§7 step 8). `is_locked=False` is a
    *draft* — Week 9's solver writes one of these per constraint it
    successfully placed, and a draft can still move on a re-solve of the
    same exam period. `is_locked=True` is final: set only by the Admin's
    explicit "Publish Final Exam Routine" action (AdminPublishedScheduleView),
    and from that moment H8 applies — this exact (room, time_slot) is
    pre-occupied input to every future solve, never a variable in it.
    """

    course = models.ForeignKey(
        Course,
        on_delete=models.CASCADE,
        related_name="published_schedule_entries",
        null=True,
        blank=True,
    )
    catalog_course = models.ForeignKey(
        CourseCatalogEntry,
        on_delete=models.CASCADE,
        related_name="published_schedule_entries",
        null=True,
        blank=True,
    )
    room = models.ForeignKey(Room, on_delete=models.PROTECT, related_name="published_schedule_entries")
    time_slot = models.ForeignKey(
        TimeSlot, on_delete=models.PROTECT, related_name="published_schedule_entries"
    )
    source_constraint = models.ForeignKey(
        ExamConstraint, on_delete=models.SET_NULL, null=True, blank=True, related_name="published_entries"
    )
    solver_run = models.ForeignKey(
        SolverRun, on_delete=models.SET_NULL, null=True, blank=True, related_name="draft_entries"
    )
    is_locked = models.BooleanField(
        default=False, help_text="H8 — a locked entry is never moved by a re-solve."
    )
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )
    published_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["time_slot__date", "time_slot__start_time"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(course__isnull=False, catalog_course__isnull=True)
                    | models.Q(course__isnull=True, catalog_course__isnull=False)
                ),
                name="published_schedule_one_course_source",
            )
        ]

    @property
    def course_entry(self):
        return self.course or self.catalog_course

    @property
    def course_code(self) -> str:
        return self.course.code if self.course_id else self.catalog_course.course_id

    @property
    def course_title(self) -> str:
        return self.course.title if self.course_id else self.catalog_course.course_name

    def __str__(self) -> str:
        state = "locked" if self.is_locked else "draft"
        return f"{self.course_entry} — {self.room} @ {self.time_slot} ({state})"


class HistoricalDataset(models.Model):
    """
    Admin — Scheduler Setup's "Upload Past Dataset" control (Spec §9 /
    Dev Plan Week 8: "file intake only — benchmarking against it is a
    Week 9 task once the solver exists"). This row just proves the file
    arrived and who uploaded it; Week 9's batch job reads `file` and
    writes the real `historical_benchmark_weight` table the Spec names
    in its architecture table — a separate thing from this raw upload,
    and not built yet. Distinct from `ExamConstraint.historical_dataset_file`,
    which is Faculty's own per-course "Upload Past Routine/Dataset".
    """

    exam_period = models.CharField(
        max_length=100, blank=True, help_text="Which exam period this dataset describes, if known."
    )
    file = models.FileField(
        upload_to="scheduler/historical_datasets/admin/%Y/%m/",
        validators=dataset_upload_validators,
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="uploaded_historical_datasets",
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)
    parsed = models.BooleanField(
        default=False, help_text="Set once Week 9's batch job has processed this file into benchmark weights."
    )

    class Meta:
        ordering = ["-uploaded_at"]

    def __str__(self) -> str:
        period = self.exam_period or "unspecified period"
        return f"Historical dataset ({period}) uploaded {self.uploaded_at:%Y-%m-%d}"


class ConflictReport(models.Model):
    """
    One conflict card (Spec §7 step 6). Written by Week 9's
    scheduler.solver.run_solver() in two situations, both with the
    `reason`/`suggested_fix_text` wording produced by the LLM when one is
    configured (llm.generate_text, used only to *explain* — Custom
    Instruction.md rule #2: "the language model only parses constraints
    and explains conflicts"; it never decides a placement) and a plain
    template sentence when it isn't:

    1. Pre-solve unsolvable: a constraint's room/slot candidate domain
       came back empty (e.g. no active room anywhere meets the required
       capacity) — flagged *before* the solver runs, course_b is null.
    2. Post-solve soft clash: two courses the solver *did* place ended up
       sharing a slot despite H3 (same instructor, or a shared enrolled
       student) — accepted rather than left unplaced, but surfaced here
       for the Admin to manually move one.

    `run_id` is kept as a plain string (Week 8's own note said it might
    become a FK "without changing anything this week already built
    against it") alongside the real `solver_run` FK Week 9 adds now that
    SolverRun exists.
    """

    run_id = models.CharField(max_length=64, db_index=True)
    solver_run = models.ForeignKey(
        SolverRun, on_delete=models.CASCADE, null=True, blank=True, related_name="conflict_reports"
    )
    course_a = models.ForeignKey(
        Course, on_delete=models.CASCADE, related_name="conflicts_as_a", null=True, blank=True
    )
    catalog_course_a = models.ForeignKey(
        CourseCatalogEntry,
        on_delete=models.CASCADE,
        related_name="conflicts_as_a",
        null=True,
        blank=True,
    )
    course_b = models.ForeignKey(
        Course, on_delete=models.CASCADE, null=True, blank=True, related_name="conflicts_as_b"
    )
    catalog_course_b = models.ForeignKey(
        CourseCatalogEntry,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="conflicts_as_b",
    )
    reason = models.CharField(max_length=200, help_text="e.g. 'Same room/time', 'Same department/time'.")
    suggested_fix_text = models.TextField(blank=True)
    resolved = models.BooleanField(default=False)
    resolution_action = models.CharField(
        max_length=20,
        blank=True,
        choices=[("accepted", "Accepted suggestion"), ("manual", "Manually reassigned")],
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(course_a__isnull=False, catalog_course_a__isnull=True)
                    | models.Q(course_a__isnull=True, catalog_course_a__isnull=False)
                ),
                name="conflict_one_primary_course",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(course_b__isnull=True, catalog_course_b__isnull=True)
                    | models.Q(course_b__isnull=False, catalog_course_b__isnull=True)
                    | models.Q(course_b__isnull=True, catalog_course_b__isnull=False)
                ),
                name="conflict_one_secondary_course",
            ),
        ]

    def __str__(self) -> str:
        course_a = self.course_a.code if self.course_a_id else self.catalog_course_a.course_id
        if self.course_b_id:
            other = f" vs {self.course_b.code}"
        elif self.catalog_course_b_id:
            other = f" vs {self.catalog_course_b.course_id}"
        else:
            other = ""
        return f"Conflict: {course_a}{other} ({self.reason})"

    @property
    def course_a_entry(self):
        return self.course_a or self.catalog_course_a

    @property
    def course_b_entry(self):
        return self.course_b or self.catalog_course_b

    @property
    def course_a_code(self) -> str:
        return self.course_a.code if self.course_a_id else self.catalog_course_a.course_id

    @property
    def course_b_code(self) -> str:
        if self.course_b_id:
            return self.course_b.code
        if self.catalog_course_b_id:
            return self.catalog_course_b.course_id
        return ""


# Exam & Classroom Conflict Resolver tables (exam room requests and bookings).
# Kept in their own module so this file stays about the older constraint intake.
from .exam_models import ExamBooking, ExamRoomRequest  # noqa: E402,F401
