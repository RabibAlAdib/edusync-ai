from django import forms
from django.contrib.auth import get_user_model

from .models import FacultyMessageEntry, SolutionFormat

User = get_user_model()


class SolutionFormatForm(forms.ModelForm):
    """Faculty upload form (Week 6). `course` and `uploaded_by` are set by
    the view, never exposed here — a Faculty user only ever uploads to a
    course they own (same FR-005-style pattern as courses.CourseForm)."""

    class Meta:
        model = SolutionFormat
        fields = ["title", "note", "image"]
        widgets = {"note": forms.Textarea(attrs={"rows": 2})}


class FacultyMessageComposeForm(forms.Form):
    faculty = forms.ModelChoiceField(
        queryset=User.objects.none(),
        label="Faculty member",
        empty_label="Select a faculty member",
    )
    subject = forms.CharField(max_length=200)
    content = forms.CharField(
        label="Message",
        widget=forms.Textarea(attrs={"rows": 5}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["faculty"].queryset = User.objects.filter(role=User.Role.FACULTY).order_by(
            "first_name", "last_name", "username"
        )
        self.fields["faculty"].label_from_instance = lambda user: (
            f"{user.get_full_name()} ({user.username})"
            if user.get_full_name()
            else user.username
        )


class FacultyMessageReplyForm(forms.ModelForm):
    class Meta:
        model = FacultyMessageEntry
        fields = ["content"]
        widgets = {"content": forms.Textarea(attrs={"rows": 3})}
