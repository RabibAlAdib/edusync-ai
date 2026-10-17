from django import forms

from .models import Evaluation


class EvaluationReviewForm(forms.ModelForm):
    """Faculty review form. `final_score` is required here even though it's
    nullable on the model (null only while PENDING, before any review)."""

    final_score = forms.IntegerField(min_value=0, required=True)

    class Meta:
        model = Evaluation
        fields = ["final_score", "faculty_feedback"]
        widgets = {"faculty_feedback": forms.Textarea(attrs={"rows": 3})}
