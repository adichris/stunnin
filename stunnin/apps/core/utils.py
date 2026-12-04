import secrets
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import redirect
from django.utils.text import slugify

CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def crockford(n):
    return "".join(secrets.choice(CROCKFORD) for _ in range(n))


def normalize_crockford(value):
    value = (value or "").upper().replace("-", "").replace(" ", "")
    return value.translate(str.maketrans({"I": "1", "L": "1", "O": "0", "U": "V"}))


def make_reference(kind):
    """Payment-style reference, e.g. STN-TKT-7K2M9QX4ABCD."""
    return f"STN-{kind}-{crockford(12)}"


def money(value):
    return Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def percent_of(amount, percent):
    return money(Decimal(amount) * Decimal(percent) / Decimal(100))


def to_pesewas(amount):
    return int(money(amount) * 100)


def unique_slug(model, value, field="slug", max_length=80, exclude_pk=None):
    base = slugify(value)[:max_length].strip("-") or "item"
    slug = base
    n = 2
    qs = model._default_manager.all()
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    while qs.filter(**{field: slug}).exists():
        suffix = f"-{n}"
        slug = base[: max_length - len(suffix)] + suffix
        n += 1
    return slug


def absolute_url(path):
    return settings.SITE_URL + path


def hx_redirect(request, url):
    """Redirect that works for both normal and HTMX requests (needed for off-site checkout pages)."""
    if getattr(request, "htmx", False):
        response = HttpResponse(status=204)
        response["HX-Redirect"] = url
        return response
    return redirect(url)
