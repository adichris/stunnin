import json
from decimal import Decimal

from django import template
from django.urls import reverse
from django.utils.html import format_html
from django.utils.safestring import mark_safe

from apps.core.phone import format_phone, mask_phone
from apps.core.signing import signed_track_url

register = template.Library()


def track_payload(track):
    return {
        "id": track.pk,
        "title": track.title,
        "artist": track.artist.stage_name,
        "artistUrl": track.artist.get_absolute_url(),
        "url": track.get_absolute_url(),
        "cover": track.cover_url,
        "srcLow": signed_track_url(track, "low"),
        "srcHigh": signed_track_url(track, "high"),
        "duration": track.duration_seconds,
        "lyrics": reverse("core:track_lyrics", args=[track.pk]) if track.lyrics else "",
    }


@register.simple_tag
def play_json(track):
    """JSON for the data-play attribute. Autoescaped by simple_tag, so safe inside attribute quotes."""
    return json.dumps(track_payload(track), separators=(",", ":"))


@register.filter
def ghs(value):
    if value in (None, ""):
        return ""
    value = Decimal(value)
    return f"GHS {value:,.2f}"


@register.filter
def duration(seconds):
    try:
        seconds = int(seconds or 0)
    except (TypeError, ValueError):
        return ""
    if seconds <= 0:
        return ""
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


@register.filter
def phone(value):
    return format_phone(value)


@register.filter
def masked_phone(value):
    return mask_phone(value)


@register.simple_tag(takes_context=True)
def query_with(context, **kwargs):
    """Current query string with some keys replaced (empty value removes the key)."""
    params = context["request"].GET.copy()
    for key, value in kwargs.items():
        if value in (None, ""):
            params.pop(key, None)
        else:
            params[key] = value
    params.pop("page", None) if "page" not in kwargs else None
    encoded = params.urlencode()
    return f"?{encoded}" if encoded else "?"


@register.simple_tag(takes_context=True)
def active(context, prefix, exact=False):
    path = context["request"].path
    hit = path == prefix if exact else path.startswith(prefix)
    return mark_safe('aria-current="page"') if hit else ""


@register.inclusion_tag("components/chip.html")
def status_chip(obj):
    label, modifier = obj.status_chip()
    return {"label": label, "modifier": modifier}


@register.simple_tag
def img(file_or_url, alt, width, height, css="", eager=False, tint=False):
    """<img> with width/height and lazy loading. Empty source renders a neutral placeholder.

    tint=True marks the image as the source for the page's colour wash (see static/js/app.js).
    """
    url = file_or_url if isinstance(file_or_url, str) else (file_or_url.url if file_or_url else "")
    if not url:
        return format_html('<span class="ph {}" role="img" aria-label="{}" style="aspect-ratio:{}/{}"></span>', css, alt, width, height)
    return format_html(
        '<img src="{}" alt="{}" width="{}" height="{}" class="{}" loading="{}" decoding="async"{}>',
        url, alt, width, height, css, "eager" if eager else "lazy", mark_safe(" data-tint-src") if tint else "",
    )


@register.simple_tag
def report_url(kind, pk):
    return reverse("catalog:report", args=[kind, pk])
