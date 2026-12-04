import io
import math
import shutil
import struct
import unittest
import wave

from django.core.files.uploadedfile import SimpleUploadedFile

from apps.catalog.models import Artist, ProcessingStatus, ReviewStatus, Track
from apps.catalog.processing import process_queue
from apps.core.models import config
from apps.core.testing import StunninTestCase, make_artist, make_staff, make_track, make_user
from apps.notifications.models import SmsMessage


def wav_bytes(seconds=1, rate=8000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(i / 10))) for i in range(seconds * rate)))
    return buf.getvalue()


class AccessTests(StunninTestCase):
    def test_fan_sent_to_join(self):
        self.client.force_login(make_user())
        response = self.client.get("/studio/")
        self.assertRedirects(response, "/join/", fetch_redirect_response=False)

    def test_pending_artist_sees_review_page(self):
        artist = make_artist(status=Artist.Status.PENDING)
        self.client.force_login(artist.user)
        response = self.client.get("/studio/tracks/")
        self.assertTemplateUsed(response, "studio/under_review.html")

    def test_artist_cannot_touch_other_artists_tracks(self):
        mine = make_artist()
        theirs = make_track(live=False)
        self.client.force_login(mine.user)
        self.assertEqual(self.client.get(f"/studio/tracks/{theirs.pk}/edit/").status_code, 404)
        self.assertEqual(self.client.post(f"/studio/tracks/{theirs.pk}/delete/").status_code, 404)
        self.assertTrue(Track.objects.filter(pk=theirs.pk).exists())

    def test_applications_switch(self):
        cfg = config()
        cfg.artist_applications_open = False
        cfg.save()
        self.client.force_login(make_user())
        self.assertTemplateUsed(self.client.get("/join/"), "studio/join_closed.html")


class UploadReviewTests(StunninTestCase):
    def setUp(self):
        super().setUp()
        self.artist = make_artist()
        self.client.force_login(self.artist.user)

    def test_rights_box_required(self):
        response = self.client.post("/studio/tracks/upload/", {
            "title": "No rights", "audio_original": SimpleUploadedFile("a.wav", wav_bytes(), "audio/wav"),
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Tick the rights statement")
        self.assertFalse(Track.objects.exists())

    def test_non_audio_rejected(self):
        response = self.client.post("/studio/tracks/upload/", {
            "title": "Fake", "rights": "on", "audio_original": SimpleUploadedFile("a.mp3", b"not audio at all", "audio/mpeg"),
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Track.objects.exists())

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg not installed")
    def test_upload_process_submit_approve(self):
        response = self.client.post("/studio/tracks/upload/", {
            "title": "Harmattan", "rights": "on", "audio_original": SimpleUploadedFile("h.wav", wav_bytes(2), "audio/wav"),
        })
        self.assertEqual(response.status_code, 302, response.context and response.context["form"].errors)
        track = Track.objects.get()
        self.assertEqual(track.status, ReviewStatus.DRAFT)
        self.assertIsNotNone(track.rights_confirmed_at)

        process_queue(log=lambda *a: None)
        track.refresh_from_db()
        self.assertEqual(track.processing_status, ProcessingStatus.READY, track.processing_error)
        self.assertTrue(track.audio_low.name.endswith(".m4a"))
        self.assertTrue(track.audio_high)
        self.assertGreaterEqual(track.duration_seconds, 1)

        self.client.post(f"/studio/tracks/{track.pk}/submit/")
        track.refresh_from_db()
        self.assertEqual(track.status, ReviewStatus.PENDING)
        self.assertFalse(Track.objects.public().filter(pk=track.pk).exists())

        self.client.force_login(make_staff())
        self.assertContains(self.client.get("/team/"), "Harmattan")
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(f"/team/review/track/{track.pk}/", {"decision": "approve"})
        track.refresh_from_db()
        self.assertEqual(track.status, ReviewStatus.APPROVED)
        self.assertTrue(Track.objects.public().filter(pk=track.pk).exists())

    def test_needs_changes_requires_note(self):
        track = make_track(self.artist, live=False, status=ReviewStatus.PENDING, processing_status=ProcessingStatus.READY)
        self.client.force_login(make_staff())
        self.client.post(f"/team/review/track/{track.pk}/", {"decision": "changes"})
        track.refresh_from_db()
        self.assertEqual(track.status, ReviewStatus.PENDING)
        self.client.post(f"/team/review/track/{track.pk}/", {"decision": "changes", "note": "Cover is blurry"})
        track.refresh_from_db()
        self.assertEqual(track.status, ReviewStatus.REJECTED)
        self.assertEqual(track.review_note, "Cover is blurry")

    def test_cannot_approve_unprocessed(self):
        track = make_track(self.artist, live=False, status=ReviewStatus.PENDING)
        self.client.force_login(make_staff())
        self.client.post(f"/team/review/track/{track.pk}/", {"decision": "approve"})
        track.refresh_from_db()
        self.assertEqual(track.status, ReviewStatus.PENDING)

    def test_payout_details_change_sends_sms(self):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post("/studio/profile/payout/", {
                "payout_network": "VOD", "payout_number": "0201234567", "payout_name": "Ama Mensah",
                "password": "a-strong-pass-123",
            })
        self.assertEqual(response.status_code, 302, response.context and response.context["form"].errors)
        self.artist.refresh_from_db()
        self.assertEqual(self.artist.payout_number, "233201234567")
        self.assertTrue(SmsMessage.objects.exists())
