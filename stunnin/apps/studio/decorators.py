import functools

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render

from apps.catalog.models import Artist


def artist_required(view):
    """Approved artists only. Pending/needs-changes artists see the review page; others go to Join."""

    @login_required
    @functools.wraps(view)
    def wrapped(request, *args, **kwargs):
        artist = getattr(request.user, "artist", None)
        if artist is None:
            return redirect("join")
        if artist.status != Artist.Status.APPROVED:
            return render(request, "studio/under_review.html", {"artist": artist}, status=403 if artist.status == Artist.Status.SUSPENDED else 200)
        request.artist = artist
        return view(request, *args, **kwargs)

    return wrapped


def staff_required(view):
    @login_required
    @functools.wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_staff:
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return wrapped


def check_in_required(view):
    @login_required
    @functools.wraps(view)
    def wrapped(request, *args, **kwargs):
        if not (request.user.is_staff or request.user.has_perm("events.check_in_tickets")):
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return wrapped
