from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db.models import Count, Sum
from django.db.models.functions import TruncDate
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.catalog.models import Artist, BookingRequest, PlayEvent, ReviewStatus, Track, TrackLike, Video
from apps.core.models import config
from apps.notifications.arkesel import queue_sms
from apps.payments.models import LedgerEntry, Tip
from apps.payments.payouts import request_payout

from .decorators import artist_required
from .forms import ArtistProfileForm, BookingStatusForm, PayoutDetailsForm, PayoutRequestForm, TrackForm, VideoForm


@login_required
def join(request):
    if getattr(request.user, "artist", None):
        return redirect("studio:overview")
    if not config().artist_applications_open:
        return render(request, "studio/join_closed.html")
    form = ArtistProfileForm(request.POST or None, request.FILES or None, user=request.user)
    if request.method == "POST" and form.is_valid():
        artist = form.save(commit=False)
        artist.status = Artist.Status.PENDING
        artist.save()
        form.save_m2m()
        messages.success(request, "Application sent. The Stunnin team will review it and text you within a few days.")
        return redirect("studio:overview")
    return render(request, "studio/join.html", {"form": form})


def join_landing(request):
    if request.user.is_authenticated:
        return join(request)
    return render(request, "studio/join_landing.html")


def plays_chart(artist, days=30):
    today = timezone.localdate()
    start = today - timedelta(days=days - 1)
    rows = (
        PlayEvent.objects.filter(track__artist=artist, created_at__date__gte=start)
        .annotate(day=TruncDate("created_at"))
        .values("day")
        .annotate(n=Count("id"))
    )
    counts = {row["day"]: row["n"] for row in rows}
    series = [(start + timedelta(days=i), counts.get(start + timedelta(days=i), 0)) for i in range(days)]
    peak = max([n for _, n in series] + [1])
    bars = [{"day": day, "count": n, "pct": round(n * 100 / peak, 1)} for day, n in series]
    return {"bars": bars, "peak": peak, "total": sum(n for _, n in series)}


@artist_required
def overview(request):
    artist = request.artist
    tracks = artist.tracks.all()
    context = {
        "artist": artist,
        "chart": plays_chart(artist),
        "followers": artist.followers.count(),
        "likes": TrackLike.objects.filter(track__artist=artist).count(),
        "total_plays": tracks.aggregate(n=Sum("play_count"))["n"] or 0,
        "balance": LedgerEntry.balance_for(artist),
        "recent_tips": Tip.objects.filter(artist=artist, status=Tip.Status.PAID)[:5],
        "top_tracks": Track.objects.public().filter(artist=artist).select_related("artist").order_by("-play_count")[:5],
        "new_bookings": artist.bookings.filter(status=BookingRequest.Status.NEW).count(),
    }
    return render(request, "studio/overview.html", context)


@login_required
def profile(request):
    artist = getattr(request.user, "artist", None)
    if artist is None:
        return redirect("join")
    if artist.status == Artist.Status.SUSPENDED:
        raise Http404
    form = ArtistProfileForm(request.POST or None, request.FILES or None, instance=artist, user=request.user)
    if request.method == "POST" and form.is_valid():
        artist = form.save(commit=False)
        if artist.status == Artist.Status.REJECTED:
            artist.status = Artist.Status.PENDING
            messages.success(request, "Thanks. Your application is back with the team for review.")
        else:
            messages.success(request, "Profile saved.")
        artist.save()
        form.save_m2m()
        return redirect("studio:profile")
    return render(request, "studio/profile.html", {"form": form, "artist": artist})


@artist_required
def payout_details(request):
    artist = request.artist
    form = PayoutDetailsForm(request.POST or None, artist=artist, user=request.user)
    if request.method == "POST" and form.is_valid():
        artist.payout_network = form.cleaned_data["payout_network"]
        if not artist.is_minor:
            artist.payout_number = form.cleaned_data["payout_number"]
            artist.payout_name = form.cleaned_data["payout_name"]
        artist.paystack_recipient_code = ""
        artist.payout_details_changed_at = timezone.now()
        artist.save()
        queue_sms(
            request.user.phone,
            "Stunnin: your payout details were just changed. If this wasn't you, reply or call the Stunnin team now.",
            "payout_details_changed",
        )
        messages.success(request, "Payout details saved. We've sent you an SMS to confirm the change.")
        return redirect("studio:earnings")
    return render(request, "studio/payout_details.html", {"form": form, "artist": artist})


# --- Tracks ---------------------------------------------------------------------------------

@artist_required
def tracks(request):
    items = request.artist.tracks.all().order_by("-created_at")
    return render(request, "studio/tracks.html", {"tracks": items})


def _own_track(request, pk):
    return get_object_or_404(Track, pk=pk, artist=request.artist)


@artist_required
def track_upload(request):
    form = TrackForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        track = form.save(commit=False)
        track.artist = request.artist
        track.status = ReviewStatus.DRAFT
        track.processing_status = "queued"
        track.rights_confirmed_at = timezone.now()
        track.save()
        messages.success(request, "Uploaded. We're preparing the audio now. Submit it for review when you're ready.")
        return redirect("studio:tracks")
    return render(request, "studio/track_form.html", {"form": form, "track": None})


@artist_required
def track_edit(request, pk):
    track = _own_track(request, pk)
    form = TrackForm(request.POST or None, request.FILES or None, instance=track)
    if request.method == "POST" and form.is_valid():
        track = form.save(commit=False)
        track.rights_confirmed_at = timezone.now()
        if "audio_original" in form.changed_data:
            track.processing_status = "queued"
            track.processing_error = ""
            if track.status == ReviewStatus.APPROVED:
                track.status = ReviewStatus.PENDING
        if track.status == ReviewStatus.REJECTED:
            track.status = ReviewStatus.DRAFT
        track.save()
        messages.success(request, "Changes saved.")
        return redirect("studio:tracks")
    return render(request, "studio/track_form.html", {"form": form, "track": track})


@artist_required
@require_POST
def track_submit(request, pk):
    track = _own_track(request, pk)
    if track.processing_status == "failed":
        messages.error(request, "This song couldn't be processed. Upload the file again, then submit it.")
    elif track.status in (ReviewStatus.DRAFT, ReviewStatus.REJECTED):
        track.status = ReviewStatus.PENDING
        track.save(update_fields=["status", "updated_at"])
        messages.success(request, f"“{track.title}” submitted for review.")
    return redirect("studio:tracks")


@artist_required
@require_POST
def track_delete(request, pk):
    track = _own_track(request, pk)
    if track.status not in (ReviewStatus.DRAFT, ReviewStatus.REJECTED):
        messages.error(request, "Only drafts can be deleted. Contact the team to take down a live song.")
        return redirect("studio:tracks")
    for field in (track.audio_original, track.audio_low, track.audio_high):
        if field:
            field.delete(save=False)
    track.delete()
    messages.success(request, "Draft deleted.")
    return redirect("studio:tracks")


# --- Videos ---------------------------------------------------------------------------------

@artist_required
def videos(request):
    return render(request, "studio/videos.html", {"videos": request.artist.videos.all()})


@artist_required
def video_form(request, pk=None):
    video = get_object_or_404(Video, pk=pk, artist=request.artist) if pk else None
    form = VideoForm(request.POST or None, request.FILES or None, instance=video)
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        obj.artist = request.artist
        if obj.status in (ReviewStatus.REJECTED, ReviewStatus.APPROVED) and form.changed_data:
            obj.status = ReviewStatus.DRAFT if obj.status == ReviewStatus.REJECTED else ReviewStatus.PENDING
        obj.save()
        messages.success(request, "Video saved. Submit it for review when you're ready.")
        return redirect("studio:videos")
    return render(request, "studio/video_form.html", {"form": form, "video": video})


@artist_required
@require_POST
def video_submit(request, pk):
    video = get_object_or_404(Video, pk=pk, artist=request.artist)
    if video.status in (ReviewStatus.DRAFT, ReviewStatus.REJECTED) and video.processing_status != "failed":
        video.status = ReviewStatus.PENDING
        video.save(update_fields=["status", "updated_at"])
        messages.success(request, f"“{video.title}” submitted for review.")
    return redirect("studio:videos")


@artist_required
@require_POST
def video_delete(request, pk):
    video = get_object_or_404(Video, pk=pk, artist=request.artist, status__in=[ReviewStatus.DRAFT, ReviewStatus.REJECTED])
    if video.video_file:
        video.video_file.delete(save=False)
    video.delete()
    messages.success(request, "Video deleted.")
    return redirect("studio:videos")


# --- Earnings, bookings ---------------------------------------------------------------------

@artist_required
def earnings(request):
    artist = request.artist
    balance = LedgerEntry.balance_for(artist)
    form = PayoutRequestForm(request.POST or None, initial={"amount": balance})
    if request.method == "POST" and form.is_valid():
        try:
            payout = request_payout(artist, form.cleaned_data["amount"])
        except ValidationError as exc:
            form.add_error("amount", exc.messages[0])
        else:
            messages.success(request, f"Payout of GHS {payout.amount_ghs} requested. The team sends payouts every week.")
            return redirect("studio:earnings")

    return render(request, "studio/earnings.html", {
        "artist": artist,
        "balance": balance,
        "form": form,
        "ledger": artist.ledger.all()[:50],
        "payouts": artist.payouts.all()[:20],
        "minimum": config().payout_minimum_ghs,
        "open_payout": artist.payouts.filter(status__in=["requested", "approved", "processing"]).first(),
    })


@artist_required
def bookings(request):
    items = request.artist.bookings.all()
    return render(request, "studio/bookings.html", {"bookings": items, "statuses": BookingRequest.Status.choices})


@artist_required
@require_POST
def booking_status(request, pk):
    booking = get_object_or_404(BookingRequest, pk=pk, artist=request.artist)
    form = BookingStatusForm(request.POST)
    if form.is_valid():
        booking.status = form.cleaned_data["status"]
        booking.save(update_fields=["status"])
    if request.htmx:
        return render(request, "studio/partials/booking_row.html", {"b": booking, "statuses": BookingRequest.Status.choices})
    return redirect("studio:bookings")
