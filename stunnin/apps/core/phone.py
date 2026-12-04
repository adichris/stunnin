"""Ghana mobile numbers: normalise to 233XXXXXXXXX and format for display."""

import re

from django import forms
from django.core.exceptions import ValidationError

INVALID_PHONE_MESSAGE = "That doesn't look like a Ghana mobile number. Use 10 digits, like 024 123 4567."

_STRIP = re.compile(r"[\s\-().]")


def normalize_ghana_phone(value):
    """Return the number as 233XXXXXXXXX or raise ValidationError.

    Accepts 0XXXXXXXXX, +233XXXXXXXXX, 233XXXXXXXXX, 00233XXXXXXXXX, with spaces or dashes.
    Ghana mobile numbers have a 9-digit national part that starts with 2 or 5.
    """
    if value is None:
        raise ValidationError(INVALID_PHONE_MESSAGE, code="invalid_phone")
    raw = _STRIP.sub("", str(value))
    if raw.startswith("+"):
        raw = raw[1:]
    if raw.startswith("00"):
        raw = raw[2:]
    if not raw.isdigit():
        raise ValidationError(INVALID_PHONE_MESSAGE, code="invalid_phone")
    if raw.startswith("233") and len(raw) == 12:
        national = raw[3:]
    elif raw.startswith("0") and len(raw) == 10:
        national = raw[1:]
    elif len(raw) == 9:
        national = raw
    else:
        raise ValidationError(INVALID_PHONE_MESSAGE, code="invalid_phone")
    if national[0] not in "25":
        raise ValidationError(INVALID_PHONE_MESSAGE, code="invalid_phone")
    return "233" + national


def try_normalize(value):
    try:
        return normalize_ghana_phone(value)
    except ValidationError:
        return None


def format_phone(value):
    """233241234567 -> 024 123 4567"""
    if not value or len(value) != 12 or not value.startswith("233"):
        return value or ""
    local = "0" + value[3:]
    return f"{local[:3]} {local[3:6]} {local[6:]}"


def mask_phone(value):
    """233241234567 -> 024 *** 4567"""
    formatted = format_phone(value)
    if len(formatted) != 12:
        return ""
    return f"{formatted[:3]} *** {formatted[-4:]}"


class GhanaPhoneField(forms.CharField):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("max_length", 20)
        kwargs.setdefault("label", "Phone number")
        kwargs.setdefault("help_text", "Your Mobile Money number, like 024 123 4567.")
        super().__init__(*args, **kwargs)

    def widget_attrs(self, widget):
        attrs = super().widget_attrs(widget)
        attrs.update({"inputmode": "tel", "autocomplete": "tel", "placeholder": "024 123 4567"})
        return attrs

    def to_python(self, value):
        value = super().to_python(value)
        if value in self.empty_values:
            return ""
        return normalize_ghana_phone(value)

    def prepare_value(self, value):
        if isinstance(value, str) and len(value) == 12 and value.startswith("233"):
            return format_phone(value)
        return value
