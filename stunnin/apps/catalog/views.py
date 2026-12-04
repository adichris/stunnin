from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import F
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.core.ratelimit import ratelimit
from apps.core.signing import signed_video_url
from apps.core.utils import absolute_url
from apps.notifications.arkesel import queue_sms

from .forms import BookingForm, ReportForm
from .models import Artist, ContentReport, Follow, Playlist, Track, TrackLike, Video


def artist_list(request):
    artists = Artist.objects.public().prefetch_related("genres").order_by("-is_featured", "stage_name")
    return render(request, "catalog/artist_list.html", {"artists": artists})


def _visible_artist(request, slug):
    artist = get_object_or_404(Artist, slug=slug)
    if not artist.is_public and not (request.user.is_staff or (request.user.is_authenticated and artist.user_id == request.user.pk)):
        raise Http404
    return artist


def artist_detail(request, slug):
    artist = _visible_artist(request, slug)
    tracks = Track.objects.public().filter(artist=artist).select_related("artist").order_by("-release_date", "-created_at")
    context = {
        "artist": artist,
        "tracks": tracks,
        "videos": Video.objects.public().filter(artist=artist)[:8],
        "events": artist.events.upcoming()[:5],
        "follower_count": artist.followers.count(),
        "is_following": request.user.is_authenticated and Follow.objects.filter(user=request.user, artist=artist).exists(),
    }
    return render(request, "catalog/artist_detail.html", context)


def _login_redirect(request, next_url):
    url = f"{reverse('accounts:login')}?next={next_url}"
    if request.htmx:
        response = HttpResponse(status=204)
        response["HX-Redirect"] = url
        return response
    return redirect(url)


@require_POST
def toggle_follow(request, slug):
    artist = get_object_or_404(Artist.objects.public(), slug=slug)
    if not request.user.is_authenticated:
        return _login_redirect(request, artist.get_absolute_url())
    existing = Follow.objects.filter(user=request.user, artist=artist)
    if existing.exists():
        existing.delete()
        following = False
    else:
        try:
            with transaction.atomic():
                Follow.objects.create(user=request.user, artist=artist)
        except IntegrityError:
            pass
        following = True
    if request.htmx:
        return render(request, "catalog/partials/follow_button.html", {
            "artist": artist, "is_following": following, "follower_count": artist.followers.count(),
        })
    return redirect(artist)


def track_detail(request, slug):
    track = get_object_or_404(Track.objects.select_related("artist", "genre"), slug=slug)
    if not track.can_stream(request.user):
        raise Http404
    more = Track.objects.public().filter(artist=track.artist).exclude(pk=track.pk).select_related("artist")[:6]
    liked = request.user.is_authenticated and TrackLike.objects.filter(user=request.user, track=track).exists()
    return render(request, "catalog/track_detail.html", {"track": track, "more": more, "liked": liked})


@require_POST
def toggle_like(request, slug):
    track = get_object_or_404(Track.objects.public(), slug=slug)
    if not request.user.is_authenticated:
        return _login_redirect(request, track.get_absolute_url())
    deleted, _ = TrackLike.objects.filter(user=request.user, track=track).delete()
    if deleted:
        Track.objects.filter(pk=track.pk, like_count__gt=0).update(like_count=F("like_count") - 1)
        liked = False
    else:
        try:
            with transaction.atomic():
                TrackLike.objects.create(user=request.user, track=track)
                Track.objects.filter(pk=track.pk).update(like_count=F("like_count") + 1)
        except IntegrityError:
            pass
        liked = True
    track.refresh_from_db(fields=["like_count"])
    if request.htmx:
        return render(request, "catalog/partials/like_button.html", {"track": track, "liked": liked})
    return redirect(track)


def playlist_detail(request, slug):
    playlist = get_object_or_404(Playlist, slug=slug)
    return render(request, "catalog/playlist_detail.html", {"playlist": playlist, "tracks": playlist.public_tracks()})


def video_list(request):
    kind = request.GET.get("kind", "")
    videos = Video.objects.public().select_related("artist", "event")
    if kind in Video.Kind.values:
        videos = videos.filter(kind=kind)
    return render(request, "catalog/video_list.html", {"videos": videos[:48], "kinds": Video.Kind.choices, "kind": kind})


def video_detail(request, slug):
    video = get_object_or_404(Video.objects.select_related("artist", "event"), slug=slug)
    if not video.can_stream(request.user):
        raise Http404
    seen = request.session.get("seen_videos", [])
    if video.pk not in seen and video.is_public:
        Video.objects.filter(pk=video.pk).update(view_count=F("view_count") + 1)
        request.session["seen_videos"] = (seen + [video.pk])[-200:]
    src = signed_video_url(video) if video.source == Video.Source.UPLOAD and video.video_file else ""
    more = Video.objects.public().exclude(pk=video.pk)
    if video.artist_id:
        more = more.filter(artist=video.artist)
    return render(request, "catalog/video_detail.html", {"video": video, "src": src, "more": more[:6]})


@ratelimit("booking", limit=5, period=3600)
def book_artist(request, slug):
    artist = get_object_or_404(Artist.objects.public(), slug=slug)
    form = BookingForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        booking = form.save(commit=False)
        booking.artist = artist
        booking.save()
        queue_sms(
            artist.contact_phone,
            f"Stunnin: new booking request from {booking.requester_name[:30]} for {booking.event_date:%d %b %Y}. "
            f"See it in your studio: {absolute_url(reverse('studio:bookings'))}",
            "booking_request",
        )
        messages.success(request, f"Request sent. {artist.stage_name}'s team will contact you on {form['phone'].value()}.")
        return redirect(artist)
    if request.method == "GET" and request.user.is_authenticated:
        form.initial.update({"requester_name": request.user.name, "phone": request.user.phone, "email": request.user.email})
    return render(request, "catalog/book.html", {"artist": artist, "form": form})


@ratelimit("report", limit=10, period=3600)
def report_content(request, kind, pk):
    model = ContentReport.MODEL_MAP.get(kind)
    if model is None:
        raise Http404
    obj = get_object_or_404(model, pk=pk)
    form = ReportForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        report = form.save(commit=False)
        report.content_kind = kind
        report.object_id = obj.pk
        report.reporter = request.user if request.user.is_authenticated else None
        report.save()
        messages.success(request, "Thanks. The Stunnin team will look at your report within 48 hours.")
        return redirect(obj.get_absolute_url())
    return render(request, "catalog/report.html", {"form": form, "obj": obj, "kind": kind})
