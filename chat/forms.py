from django import forms

from .models import SolutionFormat


class SolutionFormatForm(forms.ModelForm):
    """Faculty upload form (Week 6). `course` and `uploaded_by` are set by
    the view, never exposed here — a Faculty user only ever uploads to a
    course they own (same FR-005-style pattern as courses.CourseForm)."""

    class Meta:
        model = SolutionFormat
        fields = ["title", "note", "image"]
        widgets = {"note": forms.Textarea(attrs={"rows": 2})}
