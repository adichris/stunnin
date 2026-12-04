import hashlib
import hmac
import json
from decimal import Decimal
from unittest import mock

from django.core.exceptions import ValidationError
from django.test import override_settings

from apps.core.models import config
from apps.core.testing import StunninTestCase, make_artist, make_staff, make_ticket_type, make_user, paystack_success
from apps.events.models import TicketOrder
from apps.events.services import create_ticket_order
from apps.notifications.models import SmsMessage
from apps.payments import payouts
from apps.payments.models import LedgerEntry, Payment, Payout, Tip
from apps.payments.paystack import PaystackError
from apps.payments.services import apply_verification, create_payment

WEBHOOK = "/payments/paystack/webhook/"


def sign(body, key="sk_test_dummy"):
    return hmac.new(key.encode(), body, hashlib.sha512).hexdigest()


def make_tip(artist, amount="10.00", **extra):
    payment = create_payment(Payment.Purpose.TIP, Decimal(amount), "", "233241234567")
    return Tip.objects.create(artist=artist, supporter_name="Efua", supporter_phone="233241234567",
                              amount_ghs=Decimal(amount), payment=payment, **extra)


class WebhookTests(StunninTestCase):
    def setUp(self):
        super().setUp()
        tt = make_ticket_type()
        self.order = create_ticket_order(tt.event, {tt.pk: 1}, "Kojo", "233241234567")
        self.payment = self.order.payment

    def post(self, payload, signature=None):
        body = json.dumps(payload).encode()
        return self.client.post(WEBHOOK, body, content_type="application/json",
                                HTTP_X_PAYSTACK_SIGNATURE=sign(body) if signature is None else signature)

    def test_bad_signature_rejected(self):
        payload = {"event": "charge.success", "data": {"reference": self.payment.reference}}
        self.assertEqual(self.post(payload, signature="nope").status_code, 401)
        self.assertEqual(self.post(payload, signature="").status_code, 401)
        body = json.dumps(payload).encode()
        wrong_key = self.client.post(WEBHOOK, body, content_type="application/json",
                                     HTTP_X_PAYSTACK_SIGNATURE=sign(body, "sk_other"))
        self.assertEqual(wrong_key.status_code, 401)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.Status.INITIALIZED)

    def test_webhook_body_is_not_trusted_alone(self):
        """The webhook triggers a verify call; the verify result is what counts."""
        payload = {"event": "charge.success", "data": {"reference": self.payment.reference, "amount": 1}}
        with mock.patch("apps.payments.paystack.verify_transaction", return_value=paystack_success(self.payment)) as verify:
            self.assertEqual(self.post(payload).status_code, 200)
        verify.assert_called_once_with(self.payment.reference)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, TicketOrder.Status.PAID)

    def test_duplicate_webhooks_are_idempotent(self):
        payload = {"event": "charge.success", "data": {"reference": self.payment.reference}}
        with mock.patch("apps.payments.paystack.verify_transaction", return_value=paystack_success(self.payment)):
            for _ in range(3):
                self.assertEqual(self.post(payload).status_code, 200)
        self.assertEqual(self.order.tickets.count(), 1)

    def test_verify_failure_asks_paystack_to_retry(self):
        payload = {"event": "charge.success", "data": {"reference": self.payment.reference}}
        with mock.patch("apps.payments.paystack.verify_transaction", side_effect=PaystackError("down")):
            self.assertEqual(self.post(payload).status_code, 502)

    def test_unknown_reference_and_events_are_acknowledged(self):
        self.assertEqual(self.post({"event": "charge.success", "data": {"reference": "STN-NOPE"}}).status_code, 200)
        self.assertEqual(self.post({"event": "subscription.create", "data": {}}).status_code, 200)


class VerificationTests(StunninTestCase):
    def setUp(self):
        super().setUp()
        tt = make_ticket_type(price_ghs=Decimal("50.00"))
        self.order = create_ticket_order(tt.event, {tt.pk: 2}, "Kojo", "233241234567")
        self.payment = self.order.payment

    def test_amount_mismatch_fails_and_issues_nothing(self):
        apply_verification(self.payment.reference, paystack_success(self.payment, amount=100))
        self.payment.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.Status.FAILED)
        self.assertIsNone(self.payment.fulfilled_at)
        self.assertEqual(self.order.status, TicketOrder.Status.FAILED)
        self.assertEqual(self.order.tickets.count(), 0)

    def test_currency_mismatch_fails(self):
        apply_verification(self.payment.reference, paystack_success(self.payment, currency="NGN"))
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.Status.FAILED)

    def test_failed_after_success_is_ignored(self):
        apply_verification(self.payment.reference, paystack_success(self.payment))
        apply_verification(self.payment.reference, {"status": "failed", "reference": self.payment.reference})
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.Status.SUCCESS)

    def test_pending_stays_pending(self):
        apply_verification(self.payment.reference, {"status": "ongoing"})
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, Payment.Status.INITIALIZED)

    def test_callback_verifies_and_redirects(self):
        with mock.patch("apps.payments.paystack.verify_transaction", return_value=paystack_success(self.payment)):
            response = self.client.get(f"/payments/callback/?reference={self.payment.reference}")
        self.assertRedirects(response, self.order.get_absolute_url(), fetch_redirect_response=False)

    def test_callback_pending_goes_to_waiting_page(self):
        with mock.patch("apps.payments.paystack.verify_transaction", return_value={"status": "pending"}):
            response = self.client.get(f"/payments/callback/?trxref={self.payment.reference}")
        self.assertRedirects(response, f"/payments/pending/{self.payment.reference}/", fetch_redirect_response=False)
        self.assertEqual(self.client.get(response["Location"]).status_code, 200)

    def test_simulator_off_in_tests_and_production(self):
        self.assertEqual(self.client.get(f"/payments/simulate/{self.payment.reference}/").status_code, 404)
        with override_settings(PAYMENTS_SIMULATOR=True, DEBUG=False):
            self.assertEqual(self.client.get(f"/payments/simulate/{self.payment.reference}/").status_code, 404)


class TipTests(StunninTestCase):
    def test_tip_credits_artist_share(self):
        artist = make_artist()
        cfg = config()
        cfg.tip_artist_share_percent = Decimal("90")
        cfg.save()
        tip = make_tip(artist, "10.00")
        with self.captureOnCommitCallbacks(execute=True):
            apply_verification(tip.payment.reference, paystack_success(tip.payment))
            apply_verification(tip.payment.reference, paystack_success(tip.payment))
        tip.refresh_from_db()
        self.assertEqual(tip.status, Tip.Status.PAID)
        self.assertEqual(LedgerEntry.balance_for(artist), Decimal("9.00"))
        self.assertEqual(SmsMessage.objects.filter(purpose="tip_received").count(), 1)

    def test_support_form_starts_checkout(self):
        artist = make_artist()
        with mock.patch("apps.payments.paystack.initialize_transaction",
                        return_value={"authorization_url": "https://checkout.paystack.com/x", "access_code": "x"}) as init:
            response = self.client.post(f"/artists/{artist.slug}/support/", {
                "amount": "15", "supporter_name": "Efua", "supporter_phone": "0241234567", "message": "Big up",
            })
        self.assertEqual(response.status_code, 302, response.content[:500])
        self.assertEqual(init.call_args.kwargs["amount_pesewas"], 1500)
        self.assertEqual(Tip.objects.get().status, Tip.Status.PENDING)


class LedgerTests(StunninTestCase):
    def test_ledger_is_append_only(self):
        artist = make_artist()
        entry = LedgerEntry.objects.create(artist=artist, amount_ghs=Decimal("5"), kind=LedgerEntry.Kind.TIP, description="x")
        entry.amount_ghs = Decimal("500")
        with self.assertRaises(Exception):
            entry.save()
        with self.assertRaises(Exception):
            entry.delete()


class PayoutTests(StunninTestCase):
    def setUp(self):
        super().setUp()
        self.artist = make_artist()
        LedgerEntry.objects.create(artist=self.artist, amount_ghs=Decimal("100.00"), kind=LedgerEntry.Kind.TIP, description="Support")
        self.staff = make_staff()

    def test_request_debits_balance(self):
        payout = payouts.request_payout(self.artist, Decimal("60"))
        self.assertEqual(payout.status, Payout.Status.REQUESTED)
        self.assertEqual(LedgerEntry.balance_for(self.artist), Decimal("40.00"))
        self.assertRegex(payout.reference, r"^stn-pay-[0-9a-z]{14}$")

    def test_request_rules(self):
        with self.assertRaisesMessage(ValidationError, "up to GHS 100"):
            payouts.request_payout(self.artist, Decimal("150"))
        with self.assertRaisesMessage(ValidationError, "minimum payout"):
            payouts.request_payout(self.artist, config().payout_minimum_ghs - 1)
        payouts.request_payout(self.artist, Decimal("50"))
        with self.assertRaisesMessage(ValidationError, "already have a payout"):
            payouts.request_payout(self.artist, Decimal("30"))
        no_details = make_artist(payout=False)
        with self.assertRaisesMessage(ValidationError, "Mobile Money details"):
            payouts.request_payout(no_details, Decimal("50"))

    def test_minor_paid_to_guardian(self):
        minor = make_artist(is_minor=True, guardian_name="Mama Esi", guardian_phone="233201112222")
        self.assertEqual(minor.payout_destination(), ("MTN", "233201112222", "Mama Esi"))

    def approve(self, payout, transfer_status="pending"):
        with mock.patch("apps.payments.paystack.create_momo_recipient", return_value={"recipient_code": "RCP_1"}) as rcp, \
             mock.patch("apps.payments.paystack.initiate_transfer",
                        return_value={"status": transfer_status, "transfer_code": "TRF_1"}) as trf:
            payout = payouts.approve_and_send(payout, self.staff)
        return payout, rcp, trf

    def test_approve_sends_transfer_in_pesewas(self):
        payout = payouts.request_payout(self.artist, Decimal("60"))
        payout, rcp, trf = self.approve(payout)
        self.assertEqual(payout.status, Payout.Status.PROCESSING)
        rcp.assert_called_once()
        self.assertEqual(trf.call_args.args[:3], (6000, "RCP_1", payout.reference))
        self.artist.refresh_from_db()
        self.assertEqual(self.artist.paystack_recipient_code, "RCP_1")

    def test_transfer_success_webhook(self):
        payout, _, _ = self.approve(payouts.request_payout(self.artist, Decimal("60")))
        body = json.dumps({"event": "transfer.success", "data": {"reference": payout.reference, "transfer_code": "TRF_1"}}).encode()
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(WEBHOOK, body, content_type="application/json", HTTP_X_PAYSTACK_SIGNATURE=sign(body))
        self.assertEqual(response.status_code, 200)
        payout.refresh_from_db()
        self.assertEqual(payout.status, Payout.Status.PAID)
        self.assertEqual(LedgerEntry.balance_for(self.artist), Decimal("40.00"))
        self.assertEqual(SmsMessage.objects.filter(purpose="payout_paid").count(), 1)

    def test_transfer_failure_returns_money_once(self):
        payout, _, _ = self.approve(payouts.request_payout(self.artist, Decimal("60")))
        payouts.handle_transfer_event("transfer.failed", {"reference": payout.reference, "reason": "Invalid account"})
        payouts.handle_transfer_event("transfer.failed", {"reference": payout.reference})
        payouts.handle_transfer_event("transfer.reversed", {"reference": payout.reference})
        payout.refresh_from_db()
        self.assertEqual(payout.status, Payout.Status.FAILED)
        self.assertEqual(LedgerEntry.balance_for(self.artist), Decimal("100.00"))
        # A late success can't turn a failed payout into a paid one.
        payouts.handle_transfer_event("transfer.success", {"reference": payout.reference})
        payout.refresh_from_db()
        self.assertEqual(payout.status, Payout.Status.FAILED)

    def test_paystack_refusal_keeps_payout_retryable(self):
        payout = payouts.request_payout(self.artist, Decimal("60"))
        with mock.patch("apps.payments.paystack.create_momo_recipient", side_effect=PaystackError("Insufficient balance")):
            with self.assertRaisesMessage(ValidationError, "Insufficient balance"):
                payouts.approve_and_send(payout, self.staff)
        payout.refresh_from_db()
        self.assertEqual(payout.status, Payout.Status.APPROVED)
        payout, _, _ = self.approve(payout)
        self.assertEqual(payout.status, Payout.Status.PROCESSING)

    def test_reject_and_manual_paid(self):
        payout = payouts.request_payout(self.artist, Decimal("60"))
        payouts.reject_payout(payout, self.staff, "Wrong name on wallet")
        payout.refresh_from_db()
        self.assertEqual(payout.status, Payout.Status.REJECTED)
        self.assertEqual(LedgerEntry.balance_for(self.artist), Decimal("100.00"))

        second = payouts.request_payout(self.artist, Decimal("70"))
        payouts.mark_paid_manually(second, self.staff, "MoMo ID 123")
        second.refresh_from_db()
        self.assertEqual(second.status, Payout.Status.PAID)
        self.assertEqual(LedgerEntry.balance_for(self.artist), Decimal("30.00"))

    def test_studio_request_and_team_permissions(self):
        self.client.force_login(self.artist.user)
        response = self.client.post("/studio/earnings/", {"amount": "55"})
        self.assertEqual(response.status_code, 302)
        payout = Payout.objects.get()
        self.assertEqual(self.client.post(f"/team/payouts/{payout.pk}/", {"action": "approve"}).status_code, 403)
        self.client.force_login(self.staff)
        with mock.patch("apps.payments.paystack.create_momo_recipient", return_value={"recipient_code": "RCP_1"}), \
             mock.patch("apps.payments.paystack.initiate_transfer", return_value={"status": "success", "transfer_code": "TRF_1"}):
            response = self.client.post(f"/team/payouts/{payout.pk}/", {"action": "approve"})
        self.assertEqual(response.status_code, 302)
        payout.refresh_from_db()
        self.assertEqual(payout.status, Payout.Status.PAID)


class SmsTests(StunninTestCase):
    def test_logged_without_api_key(self):
        from apps.notifications.arkesel import send_sms

        msg = send_sms("0241234567", "Hello")
        self.assertEqual(msg.status, SmsMessage.Status.LOGGED)
        self.assertIsNone(send_sms("not a number", "Hello"))

    @override_settings(ARKESEL_API_KEY="key")
    def test_sends_via_arkesel_and_never_raises(self):
        import requests

        from apps.notifications.arkesel import send_sms

        ok = mock.Mock(ok=True, json=mock.Mock(return_value={"status": "success"}))
        with mock.patch("apps.notifications.arkesel.requests.post", return_value=ok) as post:
            msg = send_sms("0241234567", "Hello")
        self.assertEqual(msg.status, SmsMessage.Status.SENT)
        self.assertEqual(post.call_args.kwargs["json"]["recipients"], ["233241234567"])
        self.assertEqual(post.call_args.kwargs["json"]["sender"], config().sms_sender_id)
        with mock.patch("apps.notifications.arkesel.requests.post", side_effect=requests.ConnectionError("down")):
            msg = send_sms("0241234567", "Hello again")
        self.assertEqual(msg.status, SmsMessage.Status.FAILED)

    @override_settings(ARKESEL_API_KEY="key")
    def test_sms_switch_in_settings(self):
        from apps.notifications.arkesel import send_sms

        cfg = config()
        cfg.sms_enabled = False
        cfg.save()
        with mock.patch("apps.notifications.arkesel.requests.post") as post:
            msg = send_sms("0241234567", "Hello")
        post.assert_not_called()
        self.assertEqual(msg.status, SmsMessage.Status.LOGGED)

    def test_rate_limit_per_number(self):
        from apps.notifications.arkesel import send_sms

        cfg = config()
        cfg.sms_rate_limit_per_hour = 2
        cfg.save()
        statuses = [send_sms("0241234567", f"m{i}").status for i in range(3)]
        self.assertEqual(statuses[-1], SmsMessage.Status.FAILED)


class PermissionTests(StunninTestCase):
    def test_team_pages_need_staff(self):
        fan = make_user()
        self.client.force_login(fan)
        for url in ["/team/", "/team/reports/", "/team/payouts/", "/team/sales/", "/team/sales/orders.csv", "/team/check-in/"]:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(make_staff())
        for url in ["/team/", "/team/reports/", "/team/payouts/", "/team/sales/", "/team/sales/orders.csv", "/team/check-in/"]:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_anonymous_redirected_to_login(self):
        for url in ["/team/", "/studio/", "/library/"]:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertIn("/login/", response["Location"])
