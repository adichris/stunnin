from datetime import timedelta

from django.db.models import F, Q
from django.http import Http404, HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from apps.catalog.models import LANGUAGE_CHOICES, Artist, Genre, PlayEvent, Playlist, Track, Video
from apps.contests.models import TalentHunt
from apps.events.models import Event

from .ratelimit import client_ip, hit
from .signing import check_token
from .streaming import serve_protected


def home(request):
    open_hunt = (
        TalentHunt.objects.filter(status=TalentHunt.Status.OPEN, opens_at__lte=timezone.now(), closes_at__gt=timezone.now())
        .order_by("closes_at")
        .first()
    )
    upcoming = Event.objects.upcoming()
    featured_event = upcoming.filter(is_featured=True).first()
    tracks = Track.objects.public().select_related("artist")
    context = {
        "hero_hunt": open_hunt,
        "hero_event": None if open_hunt else featured_event,
        "fresh_tracks": tracks.order_by("-approved_at", "-created_at")[:12],
        "top_tracks": tracks.order_by("-play_count", "-created_at")[:10],
        "genres": Genre.objects.all()[:12],
        "playlists": Playlist.objects.filter(is_featured=True)[:6],
        "artists": Artist.objects.public().order_by("-is_featured", "-approved_at")[:10],
        "events": upcoming.prefetch_related("ticket_types")[:4],
        "videos": Video.objects.public().select_related("artist")[:6],
    }
    return render(request, "core/home.html", context)


def discover(request):
    genre_slug = request.GET.get("genre", "")
    language = request.GET.get("language", "")
    tracks = Track.objects.public().select_related("artist", "genre")
    artists = Artist.objects.public()
    if genre_slug:
        tracks = tracks.filter(genre__slug=genre_slug)
        artists = artists.filter(genres__slug=genre_slug)
    if language:
        tracks = tracks.filter(language=language)
        artists = artists.filter(languages__contains=language)
    context = {
        "genres": Genre.objects.all(),
        "languages": LANGUAGE_CHOICES,
        "genre": genre_slug,
        "language": language,
        "tracks": tracks.order_by("-play_count", "-created_at")[:40],
        "artists": artists.distinct()[:20],
    }
    return render(request, "core/discover.html", context)


def search(request):
    q = request.GET.get("q", "").strip()[:80]
    results = {}
    if len(q) >= 2:
        results = {
            "artists": Artist.objects.public().filter(Q(stage_name__icontains=q) | Q(hometown__icontains=q))[:8],
            "tracks": Track.objects.public().select_related("artist").filter(
                Q(title__icontains=q) | Q(artist__stage_name__icontains=q) | Q(featuring__icontains=q)
            )[:12],
            "videos": Video.objects.public().filter(title__icontains=q)[:6],
            "events": Event.objects.published().filter(Q(title__icontains=q) | Q(city__icontains=q) | Q(venue_name__icontains=q))[:6],
        }
    has_results = any(len(v) for v in results.values()) if results else False
    context = {"q": q, "results": results, "has_results": has_results}
    if not q:
        context["genres"] = Genre.objects.all()
    return render(request, "core/search.html", context)


def legal(request, page):
    templates = {
        "terms": "Terms of use",
        "privacy": "Privacy notice",
        "artist-agreement": "Artist agreement",
        "talent-hunt-rules": "Talent hunt rules",
    }
    if page not in templates:
        raise Http404
    return render(request, f"legal/{page}.html", {"title": templates[page]})


@require_GET
def stream_track(request, pk, quality):
    if quality not in ("low", "high"):
        raise Http404
    if not check_token(request.GET.get("t"), "track", pk, quality):
        return HttpResponseForbidden("This link has expired. Reload the page to keep listening.")
    track = get_object_or_404(Track.objects.select_related("artist"), pk=pk)
    if not track.can_stream(request.user):
        raise Http404
    field = track.stream_file_high if quality == "high" else track.stream_file_low
    if track.is_public and not (track.audio_low or track.audio_high):
        raise Http404
    return serve_protected(request, field, "audio/mp4")


@require_GET
def stream_video(request, pk):
    if not check_token(request.GET.get("t"), "video", pk):
        return HttpResponseForbidden("This link has expired. Reload the page to watch.")
    video = get_object_or_404(Video.objects.select_related("artist"), pk=pk)
    if video.source != Video.Source.UPLOAD or not video.can_stream(request.user):
        raise Http404
    return serve_protected(request, video.video_file, "video/mp4")


@require_GET
def track_lyrics(request, pk):
    """Lyrics for the Now Playing view. Same visibility rules as streaming."""
    track = get_object_or_404(Track.objects.select_related("artist"), pk=pk)
    if not track.can_stream(request.user):
        raise Http404
    lines = [line.rstrip() for line in (track.lyrics or "").splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    return JsonResponse({"id": track.pk, "title": track.title, "artist": track.artist.stage_name, "lines": lines})


PLAY_MIN_SECONDS = 30
PLAY_DEDUP_WINDOW = timedelta(minutes=10)


@require_POST
def record_play(request):
    """Play beacon from the player: counts a play after 30 s or when the track ends."""
    if hit(f"plays:{client_ip(request)}", 240, 3600):
        return JsonResponse({"counted": False, "reason": "rate_limited"}, status=429)
    try:
        track_id = int(request.POST.get("track", 0))
        seconds = max(0, min(int(float(request.POST.get("seconds", 0))), 24 * 3600))
    except (TypeError, ValueError):
        return JsonResponse({"counted": False}, status=400)
    ended = request.POST.get("ended") == "1"
    quality = "high" if request.POST.get("quality") == "high" else "low"
    track = Track.objects.filter(pk=track_id).select_related("artist").first()
    if track is None or not track.can_stream(request.user):
        return JsonResponse({"counted": False}, status=404)
    if seconds < PLAY_MIN_SECONDS and not ended:
        return JsonResponse({"counted": False, "reason": "too_short"})
    if not request.session.session_key:
        request.session.save()
    session_key = request.session.session_key
    recent = PlayEvent.objects.filter(
        track=track, session_key=session_key, created_at__gte=timezone.now() - PLAY_DEDUP_WINDOW
    ).exists()
    if recent:
        return JsonResponse({"counted": False, "reason": "duplicate"})
    PlayEvent.objects.create(
        track=track,
        user=request.user if request.user.is_authenticated else None,
        session_key=session_key,
        listened_seconds=seconds,
        quality=quality,
    )
    Track.objects.filter(pk=track.pk).update(play_count=F("play_count") + 1)
    return JsonResponse({"counted": True})


def robots(request):
    lines = ["User-agent: *", "Disallow: /studio/", "Disallow: /team/", "Disallow: /orders/", "Disallow: /stream/", "Disallow: /admin/"]
    return HttpResponse("\n".join(lines) + "\n", content_type="text/plain")


def page_not_found(request, exception=None):
    return render(request, "404.html", status=404)


def server_error(request):
    return render(request, "500.html", status=500)
