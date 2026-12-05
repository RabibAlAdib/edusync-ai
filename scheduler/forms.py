from datetime import date, timedelta

from django import forms
from django.utils import timezone

from courses.models import Course, CourseCatalogEntry
from university_data.models import UniversityFaculty
from .models import (
    BlackoutPeriod,
    ExamConstraint,
    HistoricalDataset,
    Room,
    RoomRequest,
    SchedulingAgentAssignment,
    TimeSlot,
)


def faculty_course_choices(user):
    choices = [(str(course.pk), f"{course.code} — {course.title}") for course in Course.objects.filter(
        owner=user
    ).order_by("code")]
    faculty = UniversityFaculty.objects.filter(user=user).first()
    if faculty:
        choices.extend(
            (f"catalog:{course.course_id}", f"{course.course_id} — {course.course_name}")
            for course in faculty.courses_assigned.order_by("course_id")
        )
    return choices


def resolve_faculty_course(user, selection):
    if selection.startswith("catalog:"):
        course_id = selection.partition(":")[2]
        faculty = UniversityFaculty.objects.filter(user=user).first()
        if not faculty:
            raise forms.ValidationError("No imported faculty course assignments were found.")
        try:
            return faculty.courses_assigned.get(course_id=course_id)
        except CourseCatalogEntry.DoesNotExist as exc:
            raise forms.ValidationError("Select one of your assigned courses.") from exc
    try:
        return Course.objects.get(pk=selection, owner=user)
    except (Course.DoesNotExist, ValueError) as exc:
        raise forms.ValidationError("Select one of your assigned courses.") from exc


class RoomForm(forms.ModelForm):
    """
    Admin — Buildings & Rooms' Add Room form (#71). `equipment_flags` is a
    JSONField on the model (H5 matching data); collected here as a plain
    comma-separated text field rather than asking an Admin to type JSON
    by hand, and split into a list on save.
    """

    equipment_text = forms.CharField(
        required=False,
        label="Equipment",
        help_text="Comma-separated, e.g. projector, 30_pcs",
    )

    class Meta:
        model = Room
        fields = ["floor", "room_number", "capacity", "room_type", "department_affinity", "status"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            self.fields["equipment_text"].initial = ", ".join(self.instance.equipment_flags)

    def save(self, commit=True):
        instance = super().save(commit=False)
        raw = self.cleaned_data.get("equipment_text", "")
        instance.equipment_flags = [item.strip() for item in raw.split(",") if item.strip()]
        if commit:
            instance.save()
        return instance


class ExamConstraintForm(forms.ModelForm):
    """
    Faculty exam constraints with assigned-course selection, preferred
    dates, time/room requirements, notes, and an optional dataset upload.
    The course selector is scoped to the user's owned and imported
    assignments; capacity is initialized from enrollment counts in the view.
    """

    course_selection = forms.ChoiceField(label="Course")
    preferred_dates_text = forms.CharField(
        required=False,
        label="Preferred date(s)",
        help_text="Choose one or more dates with the date picker.",
        widget=forms.HiddenInput(),
    )

    class Meta:
        model = ExamConstraint
        fields = [
            "course_selection",
            "preferred_dates_text",
            "exam_period",
            "preferred_time_slot",
            "min_capacity",
            "required_room_type",
            "preferred_building",
            "free_text_notes",
            "historical_dataset_file",
        ]
        widgets = {"free_text_notes": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        choices = faculty_course_choices(user) if user is not None else []
        self.fields["course_selection"].choices = [("", "Select a course")] + choices
        if self.instance and self.instance.pk:
            if self.instance.course_id:
                self.initial["course_selection"] = str(self.instance.course_id)
            elif self.instance.catalog_course_id:
                self.initial["course_selection"] = f"catalog:{self.instance.catalog_course_id}"
        if self.instance and self.instance.pk and self.instance.preferred_dates:
            self.fields["preferred_dates_text"].initial = ", ".join(self.instance.preferred_dates)

    def clean_course_selection(self):
        return resolve_faculty_course(self.user, self.cleaned_data["course_selection"])

    def clean_preferred_dates_text(self):
        raw = self.cleaned_data.get("preferred_dates_text", "")
        dates = [item.strip() for item in raw.split(",") if item.strip()]
        for item in dates:
            try:
                date.fromisoformat(item)
            except ValueError:
                raise forms.ValidationError(f"'{item}' isn't a valid date — use YYYY-MM-DD.")
        return dates

    def save(self, commit=True):
        instance = super().save(commit=False)
        selected_course = self.cleaned_data["course_selection"]
        if isinstance(selected_course, CourseCatalogEntry):
            instance.course = None
            instance.catalog_course = selected_course
        else:
            instance.course = selected_course
            instance.catalog_course = None
        instance.preferred_dates = self.cleaned_data.get("preferred_dates_text", [])
        if commit:
            instance.save()
        return instance


class RoomRequestForm(forms.ModelForm):
    course_selection = forms.ChoiceField(label="Course")

    ROOM_TYPES_BY_REQUEST = {
        RoomRequest.RequestType.MAKEUP_CLASS: {
            Room.RoomType.STANDARD_CLASSROOM,
            Room.RoomType.LECTURE_HALL,
        },
        RoomRequest.RequestType.EXAM_CLASS: {
            Room.RoomType.STANDARD_CLASSROOM,
            Room.RoomType.LECTURE_HALL,
            Room.RoomType.EXAM_HALL,
        },
        RoomRequest.RequestType.LAB_ROOM: {
            Room.RoomType.COMPUTER_LAB,
            Room.RoomType.SPECIALIZED_LAB,
        },
    }

    class Meta:
        model = RoomRequest
        fields = [
            "course_selection",
            "request_type",
            "room",
            "requested_date",
            "start_time",
            "end_time",
            "notes",
        ]
        widgets = {
            "requested_date": forms.DateInput(attrs={"type": "date"}),
            "start_time": forms.TimeInput(attrs={"type": "time"}),
            "end_time": forms.TimeInput(attrs={"type": "time"}),
            "notes": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields["course_selection"].choices = [("", "Select a course")] + (
            faculty_course_choices(user) if user is not None else []
        )
        request_type = self.data.get("request_type") or self.initial.get("request_type")
        rooms = Room.objects.filter(status=Room.Status.ACTIVE).select_related(
            "floor__building"
        )
        self.fields["room"].queryset = rooms
        self.room_options = dict(
            Room.objects.filter(status=Room.Status.ACTIVE).values_list("pk", "room_type")
        )
        self.room_options = {str(room_id): room_type for room_id, room_type in self.room_options.items()}
        self.fields["room"].label_from_instance = lambda room: (
            f"{room} · Floor {room.floor.floor_number} · capacity {room.capacity}"
        )
        self.fields["requested_date"].help_text = (
            f"Suggested date: {timezone.localdate() + timedelta(days=1)}. You can choose another date."
        )
        if not self.is_bound and not self.initial.get("requested_date"):
            self.initial["requested_date"] = timezone.localdate() + timedelta(days=1)

    def clean_course_selection(self):
        return resolve_faculty_course(self.user, self.cleaned_data["course_selection"])

    def clean(self):
        cleaned_data = super().clean()
        request_type = cleaned_data.get("request_type")
        room = cleaned_data.get("room")
        start_time = cleaned_data.get("start_time")
        end_time = cleaned_data.get("end_time")
        requested_date = cleaned_data.get("requested_date")
        allowed_types = self.ROOM_TYPES_BY_REQUEST.get(request_type, set())
        if room and room.room_type not in allowed_types:
            self.add_error("room", "Choose a room that matches the selected request type.")
        if start_time and end_time and start_time >= end_time:
            self.add_error("end_time", "End time must be later than start time.")
        if requested_date and requested_date < timezone.localdate():
            self.add_error("requested_date", "Choose today or a future date.")
        return cleaned_data

    def save(self, commit=True):
        instance = super().save(commit=False)
        selected_course = self.cleaned_data["course_selection"]
        if isinstance(selected_course, CourseCatalogEntry):
            instance.course = None
            instance.catalog_course = selected_course
        else:
            instance.course = selected_course
            instance.catalog_course = None
        if commit:
            instance.save()
        return instance


class FreeTextConstraintForm(forms.Form):
    """
    FR-057's free-text box: the Faculty member's own words, parsed by
    `llm.generate_text()` into the structured fields above for them to
    review and confirm (Figure 6 — "never stores unconfirmed output").
    One field; the parse step and confirmation screen live in the view.
    """

    free_text = forms.CharField(
        label="Describe your exam/routine constraint in your own words",
        widget=forms.Textarea(attrs={"rows": 4}),
        help_text="e.g. \"CSE327 final needs a 60-seat computer lab, prefer Dec 9 morning.\"",
    )


class SchedulingAgentAssignmentForm(forms.ModelForm):
    """
    Admin — Scheduling Agent assignment/reassignment (#73, FR-054). Scope
    is either one Department or one Faculty member (never both — see
    `clean()`); the view handles deactivating any prior active assignment
    for the same scope so "reassign" is one action, not delete-then-add.
    """

    class Meta:
        model = SchedulingAgentAssignment
        fields = ["department", "faculty", "agent"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from accounts.models import User

        self.fields["agent"].queryset = User.objects.filter(role=User.Role.FACULTY).order_by("username")
        self.fields["faculty"].queryset = User.objects.filter(role=User.Role.FACULTY).order_by("username")

    def clean(self):
        cleaned_data = super().clean()
        department = cleaned_data.get("department")
        faculty = cleaned_data.get("faculty")
        if not department and not faculty:
            raise forms.ValidationError("Pick either a Department or a Faculty member to assign for.")
        if department and faculty:
            raise forms.ValidationError(
                "Pick one scope, not both — a Department-wide assignment or one Faculty member's own."
            )
        return cleaned_data


class TimeSlotForm(forms.ModelForm):
    """Admin — Scheduler Setup's "Add Time Slot" inline form (#72)."""

    class Meta:
        model = TimeSlot
        fields = ["exam_period", "slot_index", "date", "start_time", "end_time"]
        widgets = {
            "date": forms.DateInput(attrs={"type": "date"}),
            "start_time": forms.TimeInput(attrs={"type": "time"}),
            "end_time": forms.TimeInput(attrs={"type": "time"}),
        }


class BlackoutPeriodForm(forms.ModelForm):
    """Admin — Scheduler Setup's "Add Blackout Period" inline form (#72,
    H6). `time_slot` left blank blacks out the whole date."""

    class Meta:
        model = BlackoutPeriod
        fields = ["exam_period", "date", "time_slot", "reason"]
        widgets = {"date": forms.DateInput(attrs={"type": "date"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["time_slot"].required = False
        self.fields["time_slot"].queryset = TimeSlot.objects.order_by("exam_period", "slot_index")


class HistoricalDatasetUploadForm(forms.ModelForm):
    """Admin — Scheduler Setup's "Upload Past Dataset" control (#72).
    File intake only this week — see HistoricalDataset's docstring."""

    class Meta:
        model = HistoricalDataset
        fields = ["exam_period", "file"]


class AgentReturnForm(forms.Form):
    """Scheduling Agent's "Return for correction" action (#75) — a note
    is required so Faculty knows what to fix (model's own `agent_note`
    help_text: "Set by the Scheduling Agent when returning this ...")."""

    note = forms.CharField(
        label="Note to Faculty (required)",
        widget=forms.Textarea(attrs={"rows": 3}),
    )


class RunSolverForm(forms.Form):
    """
    Admin — Conflict Report & Solver's "Run Solver" control (Week 9).
    `exam_period` choices are built in the view from the distinct
    exam periods that actually have a queued_for_solve constraint
    waiting — never a free-text field, so a typo can't silently solve
    for a period with nothing in it.
    """

    exam_period = forms.ChoiceField(label="Exam period")

    def __init__(self, *args, exam_period_choices=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["exam_period"].choices = exam_period_choices
