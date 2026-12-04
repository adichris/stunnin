"""ffmpeg work for uploaded audio and video. Run by `manage.py process_media` (systemd timer / cron)."""

import logging
import os
import subprocess
import tempfile
from datetime import timedelta

from django.conf import settings
from django.core.files import File
from django.db import transaction
from django.utils import timezone

from apps.core.media import local_path, probe_duration

from .models import ProcessingStatus, Track, Video

logger = logging.getLogger(__name__)
STALE_AFTER = timedelta(minutes=30)
AUDIO_BITRATES = {"low": "64k", "high": "128k"}


class ProcessingError(Exception):
    pass


def _run(cmd, timeout=600):
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ProcessingError(f"{cmd[0]} could not run: {exc}") from exc
    if result.returncode != 0:
        raise ProcessingError(result.stderr.decode(errors="replace")[-500:])


def _claim(model, pk):
    """Lock the row and move it from queued to processing. Returns the instance or None."""
    with transaction.atomic():
        obj = (
            model.objects.select_for_update(skip_locked=True)
            .filter(pk=pk, processing_status=ProcessingStatus.QUEUED)
            .first()
        )
        if obj is None:
            return None
        obj.processing_status = ProcessingStatus.PROCESSING
        obj.processing_error = ""
        obj.save(update_fields=["processing_status", "processing_error", "updated_at"])
        return obj


def transcode_audio(track):
    if not track.audio_original:
        raise ProcessingError("No audio file was uploaded.")
    with local_path(track.audio_original) as src, tempfile.TemporaryDirectory() as tmp:
        duration = probe_duration(src)
        if duration <= 0:
            raise ProcessingError("The audio file has no playable length.")
        outputs = {}
        for quality, bitrate in AUDIO_BITRATES.items():
            out = os.path.join(tmp, f"{quality}.m4a")
            _run([
                settings.FFMPEG_BINARY, "-hide_banner", "-loglevel", "error", "-y", "-i", src,
                "-vn", "-map_metadata", "-1", "-map_chapters", "-1",
                "-c:a", "aac", "-b:a", bitrate, "-ac", "2", "-ar", "44100", "-movflags", "+faststart", out,
            ])
            outputs[quality] = out
        for quality, out in outputs.items():
            field = track.audio_low if quality == "low" else track.audio_high
            if field:
                field.delete(save=False)
            with open(out, "rb") as fh:
                field.save(f"{quality}.m4a", File(fh), save=False)
    track.duration_seconds = duration


def transcode_video_mobile(video):
    """Hook for a 480p mobile rendition. Not part of the MVP: add a `video_mobile` field and an
    ffmpeg call (-vf scale=-2:480 -c:v libx264 -crf 28 -c:a aac -b:a 96k) here when needed."""
    return None


def process_video(video):
    if not video.video_file:
        raise ProcessingError("No video file was uploaded.")
    with local_path(video.video_file) as src, tempfile.TemporaryDirectory() as tmp:
        duration = probe_duration(src)
        video.duration_seconds = duration
        if not video.thumbnail:
            thumb = os.path.join(tmp, "thumb.jpg")
            at = "3" if duration > 4 else "0"
            _run([
                settings.FFMPEG_BINARY, "-hide_banner", "-loglevel", "error", "-y", "-ss", at, "-i", src,
                "-frames:v", "1", "-vf", "scale='min(1280,iw)':-2", "-q:v", "4", thumb,
            ])
            with open(thumb, "rb") as fh:
                video.thumbnail.save("thumb.jpg", File(fh), save=False)
    transcode_video_mobile(video)


def _finish(obj, error=None):
    if error:
        obj.processing_status = ProcessingStatus.FAILED
        obj.processing_error = str(error)[:1000]
    else:
        obj.processing_status = ProcessingStatus.READY
        obj.processing_error = ""
    obj.save()


def requeue_stale():
    cutoff = timezone.now() - STALE_AFTER
    n = Track.objects.filter(processing_status=ProcessingStatus.PROCESSING, updated_at__lt=cutoff).update(
        processing_status=ProcessingStatus.QUEUED
    )
    n += Video.objects.filter(processing_status=ProcessingStatus.PROCESSING, updated_at__lt=cutoff).update(
        processing_status=ProcessingStatus.QUEUED
    )
    return n


def process_queue(limit=10, log=print):
    requeue_stale()
    done = 0
    for pk in list(Track.objects.filter(processing_status=ProcessingStatus.QUEUED).values_list("pk", flat=True)[:limit]):
        track = _claim(Track, pk)
        if track is None:
            continue
        try:
            transcode_audio(track)
            _finish(track)
            log(f"Track {track.pk} ready ({track.duration_seconds}s)")
        except Exception as exc:  # noqa: BLE001 - store any failure for the artist to see
            logger.exception("Track %s failed", pk)
            _finish(track, _friendly(exc))
            log(f"Track {pk} failed: {exc}")
        done += 1
    videos = Video.objects.filter(processing_status=ProcessingStatus.QUEUED, source=Video.Source.UPLOAD)
    for pk in list(videos.values_list("pk", flat=True)[:limit]):
        video = _claim(Video, pk)
        if video is None:
            continue
        try:
            process_video(video)
            _finish(video)
            log(f"Video {video.pk} ready")
        except Exception as exc:  # noqa: BLE001
            logger.exception("Video %s failed", pk)
            _finish(video, _friendly(exc))
            log(f"Video {pk} failed: {exc}")
        done += 1
    return done


def _friendly(exc):
    text = str(exc)
    if "Invalid data" in text or "moov atom" in text:
        return "We couldn't read this file. Export it again (MP3 or WAV for audio, MP4 for video) and upload it."
    return f"Processing failed: {text[:300]}"
