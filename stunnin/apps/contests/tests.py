from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.contests.models import Contestant, TalentHunt, VoteOrder
from apps.contests.services import create_vote_order
from apps.core.testing import StunninTestCase, make_contestant, make_hunt, paystack_success
from apps.payments.models import LedgerEntry, Payment
from apps.payments.services import apply_verification


class VoteTests(StunninTestCase):
    def setUp(self):
        super().setUp()
        self.hunt = make_hunt(vote_price_ghs=Decimal("2.00"), contestant_share_percent=Decimal("25"))
        self.contestant = make_contestant(self.hunt, number=7)

    def test_price_is_server_side(self):
        order = create_vote_order(self.hunt, self.contestant, 15, "Abena", "233241234567")
        self.assertEqual(order.amount_ghs, Decimal("30.00"))
        self.assertEqual(order.payment.purpose, Payment.Purpose.VOTE)

    def test_votes_count_only_after_payment_and_once(self):
        order = create_vote_order(self.hunt, self.contestant, 10, "Abena", "233241234567")
        self.contestant.refresh_from_db()
        self.assertEqual(self.contestant.vote_total, 0)
        for _ in range(2):
            apply_verification(order.payment.reference, paystack_success(order.payment))
        self.contestant.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(order.status, VoteOrder.Status.PAID)
        self.assertEqual(self.contestant.vote_total, 10)
        self.assertEqual(LedgerEntry.balance_for(self.contestant.artist), Decimal("5.00"))

    def test_failed_payment_adds_no_votes(self):
        order = create_vote_order(self.hunt, self.contestant, 10, "Abena", "233241234567")
        apply_verification(order.payment.reference, paystack_success(order.payment, amount=1))
        self.contestant.refresh_from_db()
        self.assertEqual(self.contestant.vote_total, 0)

    def test_rules(self):
        with self.assertRaises(ValidationError):
            create_vote_order(self.hunt, self.contestant, 0, "A", "233241234567")
        with self.assertRaises(ValidationError):
            create_vote_order(self.hunt, self.contestant, self.hunt.max_votes_per_payment + 1, "A", "233241234567")
        other = make_contestant(make_hunt(), number=1)
        with self.assertRaises(ValidationError):
            create_vote_order(self.hunt, other, 1, "A", "233241234567")
        Contestant.objects.filter(pk=self.contestant.pk).update(status=Contestant.Status.WITHDRAWN)
        self.contestant.refresh_from_db()
        with self.assertRaises(ValidationError):
            create_vote_order(self.hunt, self.contestant, 1, "A", "233241234567")

    def test_closed_hunt(self):
        TalentHunt.objects.filter(pk=self.hunt.pk).update(closes_at=timezone.now() - timedelta(minutes=1))
        self.hunt.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "closed"):
            create_vote_order(self.hunt, self.contestant, 1, "A", "233241234567")

    def test_vote_view_and_tally(self):
        url = f"/hunts/{self.hunt.slug}/vote/7/"
        self.assertEqual(self.client.get(url).status_code, 200)
        with mock.patch("apps.payments.paystack.initialize_transaction",
                        return_value={"authorization_url": "https://checkout.paystack.com/v", "access_code": "v"}) as init:
            response = self.client.post(url, {"votes": "5", "voter_name": "Abena", "voter_phone": "0241234567"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(init.call_args.kwargs["amount_pesewas"], 1000)
        order = VoteOrder.objects.get()
        apply_verification(order.payment.reference, paystack_success(order.payment))
        tally = self.client.get(f"/hunts/{self.hunt.slug}/tally/")
        self.assertContains(tally, self.contestant.artist.stage_name)
        self.assertEqual(self.client.get(f"/hunts/{self.hunt.slug}/voted/{order.reference}/").status_code, 200)

    def test_hidden_tally(self):
        TalentHunt.objects.filter(pk=self.hunt.pk).update(show_live_tally=False)
        self.assertEqual(self.client.get(f"/hunts/{self.hunt.slug}/tally/").status_code, 404)

    def test_too_many_votes_in_form(self):
        response = self.client.post(f"/hunts/{self.hunt.slug}/vote/7/",
                                    {"votes": "1000", "voter_name": "Abena", "voter_phone": "0241234567"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(VoteOrder.objects.exists())
