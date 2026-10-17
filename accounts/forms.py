from django import forms
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm

from .models import Department, User


class RoleLoginForm(AuthenticationForm):
    """
    Django's built-in AuthenticationForm plus the role toggle shown on the
    mockup's pill-shaped login card (#1 Login). The role picked here is
    used only to validate against the account's actual role — it never
    grants a role, it just lets the UI show the right-looking card and
    catches a student accidentally hitting the faculty login tab.
    """

    role = forms.ChoiceField(choices=User.Role.choices, widget=forms.RadioSelect)

    def clean(self):
        cleaned_data = super().clean()
        # super().clean() has already authenticated and set self.user_cache
        # (or raised) — call get_user() directly, never self.is_valid() here,
        # since is_valid() re-enters full_clean() -> clean() and recurses.
        user = self.get_user()
        role = cleaned_data.get("role")
        if user and role and user.role != role:
            raise forms.ValidationError(
                "That account isn't registered under the %(role)s role.",
                params={"role": dict(User.Role.choices).get(role, role)},
            )
        return cleaned_data


class AdminUserCreationForm(UserCreationForm):
    """
    Admin — Users & Department Management (#70): create a User with a
    role and Department from one page. Built on Django's own
    UserCreationForm rather than hand-rolled — it already validates and
    hashes password1/password2 correctly (UserCreationForm.save()), so
    there's no reason to reimplement that here.
    """

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "email", "first_name", "last_name", "role", "department")


class DepartmentForm(forms.ModelForm):
    """Admin — Departments card: add a Department inline (code + name only;
    nothing else on the model to collect)."""

    class Meta:
        model = Department
        fields = ["code", "name"]
