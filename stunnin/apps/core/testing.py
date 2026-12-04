"""Shared test helpers: a base TestCase that clears the cache, and small factories."""

from datetime import timedelta
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from apps.accounts.models import User
from apps.catalog.models import Artist, ProcessingStatus, ReviewStatus, Track

_counter = {"n": 0}


def _next():
    _counter["n"] += 1
    return _counter["n"]


class StunninTestCase(TestCase):
    """Clears the cache (SiteConfig, rate limits) before every test."""

    def setUp(self):
        super().setUp()
        cache.clear()

    def tearDown(self):
        cache.clear()
        super().tearDown()


def make_user(phone=None, password="a-strong-pass-123", **extra):
    n = _next()
    phone = phone or f"23324{n:07d}"
    return User.objects.create_user(phone=phone, password=password, display_name=extra.pop("display_name", f"User {n}"), **extra)


def make_staff(**extra):
    return make_user(is_staff=True, is_superuser=extra.pop("is_superuser", True), **extra)


def make_artist(user=None, status=Artist.Status.APPROVED, payout=True, **extra):
    user = user if user is not None else make_user()
    fields = {"stage_name": f"Artist {_next()}", "status": status, "user": user}
    if payout:
        fields.update(payout_network="MTN", payout_number=user.phone or "233241111111", payout_name="Ama Mensah")
    fields.update(extra)
    return Artist.objects.create(**fields)


def make_track(artist=None, live=True, **extra):
    artist = artist or make_artist()
    fields = {
        "artist": artist,
        "title": f"Song {_next()}",
        "duration_seconds": 180,
        "status": ReviewStatus.APPROVED if live else ReviewStatus.DRAFT,
        "processing_status": ProcessingStatus.READY if live else ProcessingStatus.QUEUED,
    }
    fields.update(extra)
    return Track.objects.create(**fields)


def make_event(**extra):
    from apps.events.models import Event

    now = timezone.now()
    fields = {
        "title": f"Show {_next()}",
        "starts_at": now + timedelta(days=7),
        "ends_at": now + timedelta(days=7, hours=4),
        "venue_name": "National Theatre",
        "city": "Accra",
        "status": Event.Status.PUBLISHED,
    }
    fields.update(extra)
    return Event.objects.create(**fields)


def make_ticket_type(event=None, **extra):
    from apps.events.models import TicketType

    fields = {"event": event or make_event(), "name": "Regular", "price_ghs": Decimal("50.00"), "quantity": 10, "max_per_order": 5}
    fields.update(extra)
    return TicketType.objects.create(**fields)


def make_hunt(**extra):
    from apps.contests.models import TalentHunt

    now = timezone.now()
    fields = {
        "title": f"Hunt {_next()}",
        "opens_at": now - timedelta(days=1),
        "closes_at": now + timedelta(days=7),
        "status": TalentHunt.Status.OPEN,
        "vote_price_ghs": Decimal("1.00"),
        "max_votes_per_payment": 100,
        "contestant_share_percent": Decimal("20"),
    }
    fields.update(extra)
    return TalentHunt.objects.create(**fields)


def make_contestant(hunt=None, artist=None, number=1, **extra):
    from apps.contests.models import Contestant

    return Contestant.objects.create(hunt=hunt or make_hunt(), artist=artist or make_artist(), number=number, **extra)


def paystack_success(payment, **overrides):
    """A Paystack verify payload that matches the payment."""
    from apps.core.utils import to_pesewas

    data = {
        "status": "success",
        "reference": payment.reference,
        "amount": to_pesewas(payment.amount_ghs),
        "currency": payment.currency,
        "channel": "mobile_money",
        "gateway_response": "Approved",
        "paid_at": timezone.now().isoformat(),
    }
    data.update(overrides)
    return data
