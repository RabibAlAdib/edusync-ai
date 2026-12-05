"""Forms for the exam room request pages and the admin free-slot finder."""

from __future__ import annotations

import datetime as dt

from django import forms
from django.utils import timezone

from university_data.models import UniversityOffering, UniversityRoom

from .exam_data import offerings_for_faculty
from .exam_models import ExamRoomRequest
from .timeslots import SLOT_ORDER, slot_label


def _parse_sections(text: str) -> list[int]:
    numbers = []
    for part in text.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if not part.isdigit():
            raise forms.ValidationError("Sections must be numbers separated by commas, like 1,2.")
        numbers.append(int(part))
    return sorted(set(numbers))


class ExamRoomRequestForm(forms.Form):
    offering = forms.ChoiceField(label="Course")
    sections = forms.CharField(
        required=False,
        label="Sections",
        help_text="Leave empty for every section, or type numbers like 1,2.",
    )
    exam_type = forms.ChoiceField(choices=ExamRoomRequest.ExamType.choices, label="Exam type")
    window_start = forms.DateField(label="Earliest date", widget=forms.DateInput(attrs={"type": "date"}))
    window_end = forms.DateField(label="Latest date", widget=forms.DateInput(attrs={"type": "date"}))

    MAX_WINDOW_DAYS = 60

    def __init__(self, *args, user, faculty_profile=None, **kwargs):
        super().__init__(*args, **kwargs)
        if faculty_profile is not None:
            offerings = offerings_for_faculty(faculty_profile)
        else:
            offerings = UniversityOffering.objects.select_related("course").order_by("offered_course_id")
        self.fields["offering"].choices = [
            (o.offered_course_id, f"{o.course.course_id} — {o.course.course_name} ({o.term})")
            for o in offerings
        ]
        today = timezone.localdate()
        self.fields["window_start"].initial = today + dt.timedelta(days=1)
        self.fields["window_end"].initial = today + dt.timedelta(days=14)

    def clean_sections(self):
        return _parse_sections(self.cleaned_data.get("sections", ""))

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get("window_start"), cleaned.get("window_end")
        if start and end:
            if end < start:
                self.add_error("window_end", "The latest date must be on or after the earliest date.")
            elif (end - start).days > self.MAX_WINDOW_DAYS:
                self.add_error("window_end", f"Please keep the window within {self.MAX_WINDOW_DAYS} days.")
        offering_id = cleaned.get("offering")
        sections = cleaned.get("sections")
        if offering_id and sections:
            valid = set(
                UniversityOffering.objects.get(pk=offering_id).sections.values_list("section_no", flat=True)
            )
            bad = [n for n in sections if n not in valid]
            if bad:
                self.add_error("sections", f"This course has no section(s): {', '.join(map(str, bad))}.")
        return cleaned


class AgentReturnNoteForm(forms.Form):
    note = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 2, "placeholder": "Tell the faculty member what to change."}),
        max_length=500,
    )


class FreeRoomSearchForm(forms.Form):
    date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    slot = forms.ChoiceField(choices=[(s, slot_label(s)) for s in SLOT_ORDER])
    min_capacity = forms.IntegerField(required=False, min_value=0, label="Min seats")
    building = forms.ChoiceField(required=False)
    room_type = forms.ChoiceField(required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        buildings = UniversityRoom.objects.order_by().values_list("building_no", flat=True).distinct()
        types = UniversityRoom.objects.order_by().values_list("room_type", flat=True).distinct()
        self.fields["building"].choices = [("", "Any building")] + [(b, b) for b in sorted(buildings)]
        self.fields["room_type"].choices = [("", "Any type")] + [(t, t) for t in sorted(types)]
