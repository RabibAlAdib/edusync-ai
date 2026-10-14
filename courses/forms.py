from django import forms

from .models import Course


class CourseForm(forms.ModelForm):
    """Faculty create/edit form (#9). `owner` and `department` are set by
    the view, not exposed here — a Faculty user only ever creates a
    course as themselves, under their own department (FR-005)."""

    class Meta:
        model = Course
        fields = [
            "title",
            "code",
            "description",
            "drive_folder_link",
            "is_student_visible",
            "release_date",
        ]
        widgets = {
            "release_date": forms.DateInput(attrs={"type": "date"}),
            "description": forms.Textarea(attrs={"rows": 3}),
        }
