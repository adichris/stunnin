import logging
from datetime import timedelta


from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.core.models import config
from apps.core.utils import absolute_url, make_reference, money, normalize_crockford
from apps.notifications.arkesel import queue_sms
from apps.payments.models import Payment
from apps.payments.services import create_payment

from .models import Ticket, TicketOrder, TicketOrderItem, TicketType

logger = logging.getLogger("stunnin.payments")


def create_ticket_order(event, quantities, buyer_name, buyer_phone, buyer_email="", user=None):
    """Reserve seats and create the pending order + Payment atomically.

    `quantities` maps TicketType id -> requested count. Prices come from the database only.
    Ticket type rows are locked so two buyers can't take the last seats at the same time.
    """
    wanted = {int(k): int(v) for k, v in quantities.items() if int(v) > 0}
    if not wanted:
        raise ValidationError("Choose at least one ticket.")
    with transaction.atomic():
        types = list(
            TicketType.objects.select_for_update().filter(event=event, pk__in=wanted.keys()).order_by("pk")
        )
        if len(types) != len(wanted):
            raise ValidationError("One of those ticket types isn't available any more. Please choose again.")
        now = timezone.now()
        total = money(0)
        lines = []
        for tt in types:
            qty = wanted[tt.pk]
            if not tt.on_sale(now):
                raise ValidationError(f"{tt.name} tickets aren't on sale right now.")
            if qty > tt.max_per_order:
                raise ValidationError(f"You can buy up to {tt.max_per_order} {tt.name} tickets per order.")
            left = tt.available(now)
            if qty > left:
                if left == 0:
                    raise ValidationError(f"{tt.name} is sold out.")
                raise ValidationError(f"Only {left} {tt.name} tickets left. Lower the number and try again.")
            total += tt.price_ghs * qty
            lines.append((tt, qty))
        payment = create_payment(Payment.Purpose.TICKET, total, buyer_email, buyer_phone, user)
        order = TicketOrder.objects.create(
            reference=payment.reference,
            event=event,
            user=user if user is not None and user.is_authenticated else None,
            buyer_name=buyer_name,
            buyer_phone=buyer_phone,
            buyer_email=buyer_email or "",
            total_ghs=money(total),
            payment=payment,
        )
        TicketOrderItem.objects.bulk_create(
            [TicketOrderItem(order=order, ticket_type=tt, quantity=qty, unit_price_ghs=tt.price_ghs) for tt, qty in lines]
        )
    return order


def fulfil_ticket_order(payment):
    """Called inside the payment lock (payments.services.apply_verification)."""
    order = TicketOrder.objects.select_for_update().select_related("event").get(payment=payment)
    if order.status == TicketOrder.Status.PAID:
        return order
    if order.status != TicketOrder.Status.PENDING:
        logger.warning("Order %s was %s when payment arrived; issuing tickets anyway", order.reference, order.status)
    order.status = TicketOrder.Status.PAID
    order.paid_at = payment.paid_at or timezone.now()
    order.save(update_fields=["status", "paid_at"])
    tickets = []
    for item in order.items.select_related("ticket_type"):
        tickets += [Ticket(order=order, ticket_type=item.ticket_type) for _ in range(item.quantity)]
    Ticket.objects.bulk_create(tickets)
    count = len(tickets)
    queue_sms(
        order.buyer_phone,
        f"Stunnin: {count} ticket{'s' if count != 1 else ''} for {order.event.title[:40]} confirmed. "
        f"Your QR tickets: {absolute_url(order.get_absolute_url())}",
        "ticket_paid",
    )
    return order


def expire_pending_orders():
    """Release reservations older than the window. Returns the number of orders expired."""
    cutoff = timezone.now() - timedelta(minutes=config().ticket_reservation_minutes)
    expired = 0
    stale = TicketOrder.objects.filter(status=TicketOrder.Status.PENDING, created_at__lt=cutoff).values_list("pk", flat=True)
    for pk in list(stale):
        with transaction.atomic():
            order = TicketOrder.objects.select_for_update().filter(pk=pk, status=TicketOrder.Status.PENDING).first()
            if not order:
                continue
            order.status = TicketOrder.Status.EXPIRED
            order.save(update_fields=["status"])
            if order.payment_id:
                Payment.objects.filter(pk=order.payment_id, status=Payment.Status.INITIALIZED).update(
                    status=Payment.Status.ABANDONED
                )
            expired += 1
    return expired


class CheckInResult:
    do_not_call_in_templates = True  # passed to templates as a namespace of outcome names

    ADMITTED = "admitted"
    ALREADY = "already"
    INVALID = "invalid"

    def __init__(self, outcome, ticket=None, message=""):
        self.outcome = outcome
        self.ticket = ticket
        self.message = message


def check_in(event, raw_code, staff_user):
    code = normalize_crockford(raw_code)
    if code.startswith("STN"):
        code = code[3:]
    code = "STN-" + code
    with transaction.atomic():
        ticket = (
            Ticket.objects.select_for_update()
            .select_related("order", "ticket_type", "order__event")
            .filter(code=code)
            .first()
        )
        if ticket is None or ticket.order.event_id != event.pk or ticket.order.status != TicketOrder.Status.PAID:
            return CheckInResult(CheckInResult.INVALID, message="Not a ticket for this event")
        if ticket.checked_in_at:
            return CheckInResult(CheckInResult.ALREADY, ticket)
        ticket.checked_in_at = timezone.now()
        ticket.checked_in_by = staff_user
        ticket.save(update_fields=["checked_in_at", "checked_in_by"])
        return CheckInResult(CheckInResult.ADMITTED, ticket)
