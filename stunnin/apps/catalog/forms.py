from django import forms
from django.utils import timezone

from apps.core.phone import GhanaPhoneField

from .models import BookingRequest, ContentReport


class BookingForm(forms.ModelForm):
    phone = GhanaPhoneField(help_text="The artist's team will call or text you on this number.")

    class Meta:
        model = BookingRequest
        fields = ["requester_name", "phone", "email", "event_date", "location", "event_type", "budget_ghs", "message"]
        widgets = {
            "event_date": forms.DateInput(attrs={"type": "date"}),
            "message": forms.Textarea(attrs={"rows": 4}),
            "budget_ghs": forms.NumberInput(attrs={"min": 0, "step": "50", "inputmode": "decimal"}),
        }
        labels = {"email": "Email (optional)", "message": "Anything else? (optional)", "budget_ghs": "Budget in GHS (optional)"}

    def clean_event_date(self):
        date = self.cleaned_data["event_date"]
        if date < timezone.localdate():
            raise forms.ValidationError("Choose a date in the future.")
        return date


class ReportForm(forms.ModelForm):
    class Meta:
        model = ContentReport
        fields = ["reason", "details", "reporter_contact"]
        widgets = {"reason": forms.RadioSelect, "details": forms.Textarea(attrs={"rows": 4})}
        labels = {
            "details": "Tell us more",
            "reporter_contact": "Your phone or email (optional, so we can follow up)",
        }
