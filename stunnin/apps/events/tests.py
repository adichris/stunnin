from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.core.models import config
from apps.core.testing import StunninTestCase, make_event, make_staff, make_ticket_type, make_user, paystack_success
from apps.events.models import Event, Ticket, TicketOrder
from apps.events.services import CheckInResult, check_in, create_ticket_order, expire_pending_orders
from apps.notifications.models import SmsMessage
from apps.payments.models import Payment
from apps.payments.services import apply_verification


def buy(tt, qty=1, phone="233241234567"):
    return create_ticket_order(tt.event, {tt.pk: qty}, "Kojo", phone)


def pay(order):
    return apply_verification(order.payment.reference, paystack_success(order.payment))


class InventoryTests(StunninTestCase):
    def setUp(self):
        super().setUp()
        self.tt = make_ticket_type(quantity=5, max_per_order=5, price_ghs=Decimal("50.00"))

    def test_price_comes_from_database(self):
        order = buy(self.tt, 3)
        self.assertEqual(order.total_ghs, Decimal("150.00"))
        self.assertEqual(order.payment.amount_ghs, Decimal("150.00"))
        self.assertEqual(order.payment.purpose, Payment.Purpose.TICKET)

    def test_pending_orders_hold_seats(self):
        buy(self.tt, 4)
        self.assertEqual(self.tt.available(), 1)
        with self.assertRaisesMessage(ValidationError, "Only 1 Regular tickets left"):
            buy(self.tt, 2)

    def test_sold_out(self):
        pay(buy(self.tt, 5))
        with self.assertRaisesMessage(ValidationError, "sold out"):
            buy(self.tt, 1)

    def test_max_per_order(self):
        self.tt.max_per_order = 2
        self.tt.save()
        with self.assertRaises(ValidationError):
            buy(self.tt, 3)

    def test_not_on_sale(self):
        self.tt.sales_start = timezone.now() + timedelta(days=1)
        self.tt.save()
        with self.assertRaisesMessage(ValidationError, "aren't on sale"):
            buy(self.tt, 1)

    def test_cancelled_event(self):
        Event.objects.filter(pk=self.tt.event_id).update(status=Event.Status.CANCELLED)
        self.tt.refresh_from_db()
        with self.assertRaises(ValidationError):
            buy(self.tt, 1)

    def test_expired_reservation_releases_seats(self):
        order = buy(self.tt, 5)
        self.assertEqual(self.tt.available(), 0)
        TicketOrder.objects.filter(pk=order.pk).update(created_at=timezone.now() - timedelta(minutes=30))
        self.assertEqual(self.tt.available(), 5)  # held seats lapse on their own...
        self.assertEqual(expire_pending_orders(), 1)  # ...and the cleanup job marks the order
        order.refresh_from_db()
        order.payment.refresh_from_db()
        self.assertEqual(order.status, TicketOrder.Status.EXPIRED)
        self.assertEqual(order.payment.status, Payment.Status.ABANDONED)

    def test_reservation_window_from_settings(self):
        cfg = config()
        cfg.ticket_reservation_minutes = 60
        cfg.save()
        order = buy(self.tt, 5)
        TicketOrder.objects.filter(pk=order.pk).update(created_at=timezone.now() - timedelta(minutes=30))
        self.assertEqual(self.tt.available(), 0)
        self.assertEqual(expire_pending_orders(), 0)

    def test_payment_issues_tickets_once(self):
        order = buy(self.tt, 2)
        with self.captureOnCommitCallbacks(execute=True):
            pay(order)
        with self.captureOnCommitCallbacks(execute=True):
            pay(order)  # webhook + callback both arrive
        order.refresh_from_db()
        self.assertEqual(order.status, TicketOrder.Status.PAID)
        self.assertEqual(order.tickets.count(), 2)
        self.assertEqual(SmsMessage.objects.filter(purpose="ticket_paid").count(), 1)
        codes = list(order.tickets.values_list("code", flat=True))
        for code in codes:
            self.assertRegex(code, r"^STN-[0-9A-Z]{8}$")


class CheckoutViewTests(StunninTestCase):
    def setUp(self):
        super().setUp()
        self.tt = make_ticket_type(price_ghs=Decimal("20.00"))
        self.event = self.tt.event

    def test_checkout_redirects_to_paystack(self):
        url = f"/events/{self.event.slug}/checkout/"
        with mock.patch("apps.payments.paystack.initialize_transaction",
                        return_value={"authorization_url": "https://checkout.paystack.com/abc", "access_code": "abc"}) as init:
            response = self.client.post(url, {f"q_{self.tt.pk}": "2", "buyer_name": "Kojo", "buyer_phone": "024 123 4567"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "https://checkout.paystack.com/abc")
        kwargs = init.call_args.kwargs
        self.assertEqual(kwargs["amount_pesewas"], 4000)
        self.assertEqual(kwargs["email"], f"233241234567@{config().payment_fallback_email_domain}")

    def test_tampered_quantity_for_other_event_ignored(self):
        other = make_ticket_type(price_ghs=Decimal("1.00"))
        response = self.client.get(f"/events/{self.event.slug}/checkout/?q_{other.pk}=2")
        self.assertEqual(response.status_code, 302)  # nothing valid chosen: back to the event

    def test_paystack_down_marks_order_failed(self):
        from apps.payments.paystack import PaystackError

        with mock.patch("apps.payments.paystack.initialize_transaction", side_effect=PaystackError("timeout")):
            response = self.client.post(f"/events/{self.event.slug}/checkout/",
                                        {f"q_{self.tt.pk}": "1", "buyer_name": "Kojo", "buyer_phone": "0241234567"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(TicketOrder.objects.get().status, TicketOrder.Status.FAILED)
        self.assertEqual(self.tt.available(), self.tt.quantity)

    def test_order_page_shows_qr_codes(self):
        order = buy(self.tt, 2)
        pay(order)
        response = self.client.get(order.get_absolute_url())
        self.assertContains(response, "<svg", count=None)
        for ticket in order.tickets.all():
            self.assertContains(response, ticket.code)
        cal = self.client.get(order.get_absolute_url() + "calendar.ics")
        self.assertEqual(cal["Content-Type"].split(";")[0], "text/calendar")


class CheckInTests(StunninTestCase):
    def setUp(self):
        super().setUp()
        self.tt = make_ticket_type()
        self.event = self.tt.event
        self.order = buy(self.tt, 2)
        pay(self.order)
        self.ticket = self.order.tickets.first()
        self.staff = make_staff()

    def test_admit_then_already(self):
        result = check_in(self.event, self.ticket.code, self.staff)
        self.assertEqual(result.outcome, CheckInResult.ADMITTED)
        result = check_in(self.event, self.ticket.code, self.staff)
        self.assertEqual(result.outcome, CheckInResult.ALREADY)

    def test_typed_code_is_forgiving(self):
        typed = self.ticket.code.lower().replace("-", " ").replace("0", "o")
        self.assertEqual(check_in(self.event, typed, self.staff).outcome, CheckInResult.ADMITTED)
        self.assertEqual(check_in(self.event, self.ticket.code[4:], self.staff).outcome, CheckInResult.ALREADY)

    def test_wrong_event_and_unpaid_refused(self):
        other = make_event()
        self.assertEqual(check_in(other, self.ticket.code, self.staff).outcome, CheckInResult.INVALID)
        self.assertEqual(check_in(self.event, "STN-ZZZZZZZZ", self.staff).outcome, CheckInResult.INVALID)
        unpaid = buy(self.tt, 1)
        stray = Ticket.objects.create(order=unpaid, ticket_type=self.tt)
        self.assertEqual(check_in(self.event, stray.code, self.staff).outcome, CheckInResult.INVALID)

    def test_scan_endpoint_permissions_and_results(self):
        url = f"/team/check-in/{self.event.slug}/scan/"
        fan = make_user()
        self.client.force_login(fan)
        self.assertEqual(self.client.post(url, {"code": self.ticket.code}).status_code, 403)

        door = make_user()
        door.user_permissions.add(Permission.objects.get(codename="check_in_tickets"))
        self.client.force_login(door)
        self.assertEqual(self.client.get(f"/team/check-in/{self.event.slug}/").status_code, 200)
        response = self.client.post(url, {"code": self.ticket.code}, HTTP_HX_REQUEST="true")
        self.assertContains(response, "Admitted")
        response = self.client.post(url, {"code": self.ticket.code}, HTTP_HX_REQUEST="true")
        self.assertContains(response, "Already checked in")
        response = self.client.post(url, {"code": "STN-00000000"}, HTTP_HX_REQUEST="true")
        self.assertContains(response, "Not a ticket for this event")
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.checked_in_by, door)
