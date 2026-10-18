from datetime import date

from django import forms

from .models import (
    BlackoutPeriod,
    ExamConstraint,
    HistoricalDataset,
    Room,
    SchedulingAgentAssignment,
    TimeSlot,
)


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
    Faculty — Exam & Routine Constraints Upload (#74): preferred date(s),
    time slot, room requirement, optional free-text notes, optional past
    routine/dataset upload.

    One deviation from this docstring's original plan, worth stating per
    Custom Instruction.md's "say so in one line" rule: FACULTY_NAV's
    "Exam & Routine Constraints" entry is a single cross-course link, not
    a per-course one (unlike "Sources" / "Solution Formats", which live
    on each course's own row) — so `course` can't be taken from the URL
    the way CourseForm takes it. `course` is exposed here instead,
    scoped to the requesting Faculty user's own courses via `__init__`'s
    `user` kwarg (FR-005 still holds: the queryset, not just a view
    check, is what keeps another Faculty member's course off the list).
    `min_capacity` still defaults from the course's real enrollment count
    (see scheduler.models' module docstring) via the view's `initial`,
    editable either way.
    """

    preferred_dates_text = forms.CharField(
        required=False,
        label="Preferred date(s)",
        help_text="Comma-separated, YYYY-MM-DD — e.g. 2026-12-08, 2026-12-10",
    )

    class Meta:
        model = ExamConstraint
        fields = [
            "course",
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
        if user is not None:
            from courses.models import Course

            self.fields["course"].queryset = Course.objects.filter(owner=user).order_by("code")
        if self.instance and self.instance.pk and self.instance.preferred_dates:
            self.fields["preferred_dates_text"].initial = ", ".join(self.instance.preferred_dates)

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
        instance.preferred_dates = self.cleaned_data.get("preferred_dates_text", [])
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
