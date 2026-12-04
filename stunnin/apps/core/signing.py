"""Signed, expiring URLs for protected media (audio and uploaded video)."""

from django.core import signing
from django.urls import reverse

from .models import config

_SALT = "stunnin.media"


def _signer():
    return signing.TimestampSigner(salt=_SALT)


def _payload(kind, pk, quality=""):
    return f"{kind}:{pk}:{quality}"


def make_token(kind, pk, quality=""):
    return _signer().sign(_payload(kind, pk, quality))


def check_token(token, kind, pk, quality=""):
    if not token:
        return False
    try:
        value = _signer().unsign(token, max_age=config().stream_link_hours * 3600)
    except signing.BadSignature:  # includes SignatureExpired
        return False
    return value == _payload(kind, pk, quality)


def signed_track_url(track, quality):
    url = reverse("core:stream_track", args=[track.pk, quality])
    return f"{url}?t={make_token('track', track.pk, quality)}"


def signed_video_url(video):
    url = reverse("core:stream_video", args=[video.pk])
    return f"{url}?t={make_token('video', video.pk)}"
