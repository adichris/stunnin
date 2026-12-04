from django import forms
from django.contrib.auth import authenticate, password_validation

from apps.core.phone import GhanaPhoneField

from .models import User


class SignupForm(forms.Form):
    display_name = forms.CharField(label="Your name", max_length=80, widget=forms.TextInput(attrs={"autocomplete": "name"}))
    phone = GhanaPhoneField(help_text="We'll send ticket and reset codes here.")
    email = forms.EmailField(label="Email (optional)", required=False, widget=forms.EmailInput(attrs={"autocomplete": "email"}))
    password = forms.CharField(label="Password", widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
                               help_text="At least 8 characters.")

    def clean_phone(self):
        phone = self.cleaned_data["phone"]
        if User.objects.filter(phone=phone).exists():
            raise forms.ValidationError("There's already an account with this number. Log in or reset your password.")
        return phone

    def clean_email(self):
        email = (self.cleaned_data.get("email") or "").strip().lower()
        if email and User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("There's already an account with this email. Log in or reset your password.")
        return email

    def clean(self):
        cleaned = super().clean()
        password = cleaned.get("password")
        if password:
            probe = User(display_name=cleaned.get("display_name", ""), email=cleaned.get("email") or None, phone=cleaned.get("phone"))
            try:
                password_validation.validate_password(password, probe)
            except forms.ValidationError as exc:
                self.add_error("password", exc)
        return cleaned

    def save(self):
        data = self.cleaned_data
        return User.objects.create_user(
            phone=data["phone"], email=data["email"] or None, password=data["password"], display_name=data["display_name"],
        )


class LoginForm(forms.Form):
    identifier = forms.CharField(label="Phone number or email", max_length=120,
                                 widget=forms.TextInput(attrs={"autocomplete": "username", "autofocus": True}))
    password = forms.CharField(label="Password", widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))

    def __init__(self, request=None, *args, **kwargs):
        self.request = request
        self.user = None
        super().__init__(*args, **kwargs)

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("identifier") and cleaned.get("password"):
            self.user = authenticate(self.request, username=cleaned["identifier"], password=cleaned["password"])
            if self.user is None:
                raise forms.ValidationError("That phone number or email and password don't match. Check them and try again.")
        return cleaned


class ResetRequestForm(forms.Form):
    identifier = forms.CharField(label="Phone number or email", max_length=120,
                                 widget=forms.TextInput(attrs={"autocomplete": "username"}))


class ResetConfirmForm(forms.Form):
    code = forms.CharField(label="6-digit code", max_length=6, min_length=6,
                           widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "one-time-code"}))
    new_password = forms.CharField(label="New password", widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_new_password(self):
        password = self.cleaned_data["new_password"]
        password_validation.validate_password(password, self.user)
        return password


class ProfileForm(forms.ModelForm):
    phone = GhanaPhoneField()

    class Meta:
        model = User
        fields = ["display_name", "phone", "email"]
        labels = {"display_name": "Your name", "email": "Email (optional)"}

    def clean_phone(self):
        phone = self.cleaned_data["phone"]
        if User.objects.filter(phone=phone).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Another account already uses this number.")
        return phone

    def clean_email(self):
        email = (self.cleaned_data.get("email") or "").strip().lower() or None
        if email and User.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Another account already uses this email.")
        return email


class DeleteAccountForm(forms.Form):
    password = forms.CharField(label="Your password", widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))
    confirm = forms.BooleanField(label="I understand my account and personal details will be deleted. Tickets and payment records are kept for accounting.")

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_password(self):
        password = self.cleaned_data["password"]
        if not self.user.check_password(password):
            raise forms.ValidationError("That password isn't right.")
        return password
