import html
import json
import re
from unittest import mock

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.test import override_settings

from apps.catalog.models import Artist, PlayEvent, ReviewStatus, Track
from apps.core.models import SiteConfig, config
from apps.core.phone import format_phone, mask_phone, normalize_ghana_phone
from apps.core.signing import check_token, make_token, signed_track_url
from apps.core.testing import StunninTestCase, make_artist, make_staff, make_track, make_user
from apps.core.utils import normalize_crockford, to_pesewas


class PhoneTests(StunninTestCase):
    def test_accepted_formats(self):
        for raw in ["0241234567", "024 123 4567", "024-123-4567", "+233241234567", "233241234567",
                    "00233241234567", "+233 (0)24 123 4567".replace("(0)", ""), "241234567", "0551234567", "0201234567"]:
            with self.subTest(raw=raw):
                self.assertRegex(normalize_ghana_phone(raw), r"^233[25]\d{8}$")
        self.assertEqual(normalize_ghana_phone("024 123 4567"), "233241234567")

    def test_rejected(self):
        for raw in ["", None, "12345", "0341234567", "02412345678", "abc", "+44 7700 900123", "024123456x"]:
            with self.subTest(raw=raw), self.assertRaises(ValidationError):
                normalize_ghana_phone(raw)

    def test_display(self):
        self.assertEqual(format_phone("233241234567"), "024 123 4567")
        self.assertEqual(mask_phone("233241234567"), "024 *** 4567")


class UtilsTests(StunninTestCase):
    def test_pesewas(self):
        from decimal import Decimal

        self.assertEqual(to_pesewas(Decimal("50.00")), 5000)
        self.assertEqual(to_pesewas(Decimal("1.10")), 110)

    def test_crockford_normalises_lookalikes(self):
        self.assertEqual(normalize_crockford("stn-hk7q oi l"), "STNHK7Q011")


class SigningTests(StunninTestCase):
    def test_token_is_bound_to_object_and_quality(self):
        token = make_token("track", 5, "low")
        self.assertTrue(check_token(token, "track", 5, "low"))
        self.assertFalse(check_token(token, "track", 5, "high"))
        self.assertFalse(check_token(token, "track", 6, "low"))
        self.assertFalse(check_token(token, "video", 5, "low"))
        self.assertFalse(check_token("", "track", 5, "low"))
        self.assertFalse(check_token(token + "x", "track", 5, "low"))

    def test_token_expires(self):
        token = make_token("track", 5, "low")
        hours = config().stream_link_hours
        with mock.patch("django.core.signing.time.time", return_value=__import__("time").time() + hours * 3600 + 5):
            self.assertFalse(check_token(token, "track", 5, "low"))


class StreamingTests(StunninTestCase):
    def setUp(self):
        super().setUp()
        self.track = make_track()
        self.track.audio_low.save("low.m4a", ContentFile(b"0123456789" * 100), save=True)

    def test_unsigned_url_refused(self):
        response = self.client.get(f"/stream/track/{self.track.pk}/low/")
        self.assertEqual(response.status_code, 403)

    def test_wrong_token_refused(self):
        token = make_token("track", self.track.pk, "high")
        response = self.client.get(f"/stream/track/{self.track.pk}/low/?t={token}")
        self.assertEqual(response.status_code, 403)

    def test_signed_url_streams_whole_file(self):
        response = self.client.get(signed_track_url(self.track, "low"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Accept-Ranges"], "bytes")
        self.assertEqual(b"".join(response.streaming_content), b"0123456789" * 100)
        self.assertEqual(response["Content-Type"], "audio/mp4")

    def test_range_request_returns_206(self):
        response = self.client.get(signed_track_url(self.track, "low"), HTTP_RANGE="bytes=10-19")
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response["Content-Range"], "bytes 10-19/1000")
        self.assertEqual(response["Content-Length"], "10")
        self.assertEqual(b"".join(response.streaming_content), b"0123456789")

    def test_suffix_and_open_ranges(self):
        response = self.client.get(signed_track_url(self.track, "low"), HTTP_RANGE="bytes=-5")
        self.assertEqual(response["Content-Range"], "bytes 995-999/1000")
        response = self.client.get(signed_track_url(self.track, "low"), HTTP_RANGE="bytes=990-")
        self.assertEqual(response["Content-Range"], "bytes 990-999/1000")

    def test_unsatisfiable_range(self):
        response = self.client.get(signed_track_url(self.track, "low"), HTTP_RANGE="bytes=5000-")
        self.assertEqual(response.status_code, 416)

    def test_unapproved_track_hidden_from_public(self):
        Track.objects.filter(pk=self.track.pk).update(status=ReviewStatus.PENDING)
        url = signed_track_url(self.track, "low")
        self.assertEqual(self.client.get(url).status_code, 404)
        # ...but the owner and the team can listen while it's in review.
        self.client.force_login(self.track.artist.user)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.force_login(make_staff())
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_suspended_artist_hidden(self):
        Artist.objects.filter(pk=self.track.artist_id).update(status=Artist.Status.SUSPENDED)
        self.assertEqual(self.client.get(signed_track_url(self.track, "low")).status_code, 404)

    @override_settings(MEDIA_X_ACCEL=True)
    def test_production_hands_off_to_nginx(self):
        response = self.client.get(signed_track_url(self.track, "low"))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response["X-Accel-Redirect"].startswith("/_protected/audio/low/"))


class PlayCountTests(StunninTestCase):
    def setUp(self):
        super().setUp()
        self.track = make_track()

    def beacon(self, seconds, ended="0"):
        return self.client.post("/api/plays/", {"track": self.track.pk, "seconds": seconds, "quality": "low", "ended": ended})

    def test_short_listen_not_counted(self):
        self.assertFalse(self.beacon(10).json()["counted"])
        self.assertEqual(PlayEvent.objects.count(), 0)

    def test_thirty_seconds_counts_once_per_window(self):
        self.assertTrue(self.beacon(31).json()["counted"])
        self.assertEqual(self.beacon(45).json()["reason"], "duplicate")
        self.track.refresh_from_db()
        self.assertEqual(self.track.play_count, 1)

    def test_track_end_counts_even_if_short(self):
        self.assertTrue(self.beacon(12, ended="1").json()["counted"])

    def test_unapproved_track_not_counted(self):
        Track.objects.filter(pk=self.track.pk).update(status=ReviewStatus.PENDING)
        self.assertEqual(self.beacon(60).status_code, 404)


class PlayerContractTests(StunninTestCase):
    """Track rows carry the JSON the persistent player reads (static/js/player.js)."""

    def test_track_page_has_play_payload(self):
        track = make_track(title="Harmattan")
        page = self.client.get(track.get_absolute_url()).content.decode()
        raw = re.search(r'data-play="([^"]+)"', page)
        self.assertIsNotNone(raw)
        payload = json.loads(html.unescape(raw.group(1)))
        self.assertEqual(set(payload), {"id", "title", "artist", "artistUrl", "url", "cover", "srcLow", "srcHigh", "duration", "lyrics"})
        self.assertEqual(payload["lyrics"], "")  # no lyrics, so the player hides the lyrics view
        self.assertEqual(payload["id"], track.pk)
        self.assertEqual(payload["title"], "Harmattan")
        self.assertIn("?t=", payload["srcLow"])
        self.assertEqual(self.client.get(payload["srcHigh"]).status_code, 404)  # no file yet, but the token is accepted

    def test_player_lives_outside_swapped_region(self):
        page = self.client.get("/").content.decode()
        self.assertIn('id="player"', page)
        self.assertIn('id="page"', page)
        self.assertLess(page.index('id="page"'), page.index('id="player"'))

    def test_htmx_boosted_request_still_returns_full_page(self):
        response = self.client.get("/discover/", HTTP_HX_REQUEST="true", HTTP_HX_BOOSTED="true")
        self.assertEqual(response.status_code, 200)
        self.assertIn("HX-Request", response.get("Vary", ""))


class LyricsEndpointTests(StunninTestCase):
    def test_public_track_lyrics_json(self):
        track = make_track(title="Sing", lyrics="Line one\n\nLine two\n\n")
        page = self.client.get(track.get_absolute_url()).content.decode()
        payload = json.loads(html.unescape(re.search(r'data-play="([^"]+)"', page).group(1)))
        data = self.client.get(payload["lyrics"]).json()
        self.assertEqual(data["title"], "Sing")
        self.assertEqual(data["lines"], ["Line one", "", "Line two"])

    def test_unreleased_track_lyrics_hidden(self):
        track = make_track(live=False, lyrics="Secret")
        self.assertEqual(self.client.get(f"/api/tracks/{track.pk}/lyrics/").status_code, 404)
        self.client.force_login(track.artist.user)
        self.assertEqual(self.client.get(f"/api/tracks/{track.pk}/lyrics/").status_code, 200)


class SiteConfigTests(StunninTestCase):
    def test_singleton_and_cache_refresh(self):
        cfg = config()
        self.assertEqual(cfg.pk, 1)
        cfg.payout_minimum_ghs = 77
        cfg.save()
        self.assertEqual(config().payout_minimum_ghs, 77)
        self.assertEqual(SiteConfig.objects.count(), 1)
        with self.assertRaises(ValueError):
            cfg.delete()

    def test_settings_page_requires_permission(self):
        self.assertEqual(self.client.get("/team/settings/").status_code, 302)  # login
        self.client.force_login(make_user())
        self.assertEqual(self.client.get("/team/settings/").status_code, 403)
        self.client.force_login(make_user(is_staff=True))  # staff without the permission
        self.assertEqual(self.client.get("/team/settings/").status_code, 403)

    def test_team_can_change_settings(self):
        self.client.force_login(make_staff())
        response = self.client.get("/team/settings/")
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "sk_test_dummy")  # secrets are never shown
        form = response.context["form"]
        data = {}
        for name, field in form.fields.items():
            value = form.initial.get(name, field.initial)
            if isinstance(value, bool):
                if value:
                    data[name] = "on"
            elif value is not None:
                data[name] = value
        data.pop("signups_open", None)  # unticked checkbox
        data["tagline"] = "New tagline"
        response = self.client.post("/team/settings/", data)
        self.assertEqual(response.status_code, 302, response.context and response.context["form"].errors)
        self.assertEqual(config().tagline, "New tagline")
        self.assertFalse(config().signups_open)
        self.client.logout()
        self.assertTemplateUsed(self.client.get("/signup/"), "accounts/signup_closed.html")

    def test_upload_limit_comes_from_settings(self):
        from apps.core.media import validate_audio_upload

        cfg = config()
        cfg.max_audio_upload_mb = 1
        cfg.save()
        big = ContentFile(b"0" * (2 * 1024 * 1024), name="big.mp3")
        with self.assertRaises(ValidationError):
            validate_audio_upload(big)


class PublicPagesTests(StunninTestCase):
    def test_pages_render(self):
        track = make_track()
        for url in ["/", "/discover/", "/search/?q=song", "/artists/", track.artist.get_absolute_url(), track.get_absolute_url(),
                    "/events/", "/hunts/", "/videos/", "/terms/", "/privacy/", "/robots.txt", "/login/", "/signup/"]:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.get("/no-such-page/").status_code, 404)

    def test_pending_artist_not_public(self):
        artist = make_artist(status=Artist.Status.PENDING)
        self.assertEqual(self.client.get(artist.get_absolute_url()).status_code, 404)
