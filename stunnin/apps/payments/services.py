"""Collection flow shared by tickets, votes and support: initialise, verify, fulfil (idempotently)."""

import logging

from django.conf import settings
from django.core.mail import mail_admins
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.core.models import config
from apps.core.utils import absolute_url, make_reference, money, to_pesewas

from . import paystack
from .models import Payment

logger = logging.getLogger("stunnin.payments")

REFERENCE_CODES = {Payment.Purpose.TICKET: "TKT", Payment.Purpose.VOTE: "VOT", Payment.Purpose.TIP: "TIP"}


def simulator_enabled():
    return bool(settings.PAYMENTS_SIMULATOR and settings.DEBUG)


def payment_email(email, phone):
    return email or f"{phone}@{config().payment_fallback_email_domain}"


def create_payment(purpose, amount, email, phone, user=None):
    """Create the Payment row (call inside the order's transaction)."""
    return Payment.objects.create(
        reference=make_reference(REFERENCE_CODES[purpose]),
        purpose=purpose,
        amount_ghs=money(amount),
        email=payment_email(email, phone),
        phone=phone or "",
        user=user if user is not None and user.is_authenticated else None,
    )


def initialize(payment, metadata=None):
    """Return the URL the buyer must go to. Raises PaystackError."""
    if simulator_enabled():
        url = reverse("payments:simulate", args=[payment.reference])
        Payment.objects.filter(pk=payment.pk).update(authorization_url=absolute_url(url))
        return url
    data = paystack.initialize_transaction(
        email=payment.email,
        amount_pesewas=to_pesewas(payment.amount_ghs),
        reference=payment.reference,
        callback_url=absolute_url(reverse("payments:callback")),
        metadata={"purpose": payment.purpose, **(metadata or {})},
    )
    Payment.objects.filter(pk=payment.pk).update(
        paystack_access_code=data.get("access_code", ""), authorization_url=data.get("authorization_url", "")
    )
    return data["authorization_url"]


def verify_and_apply(payment):
    """Ask Paystack for the transaction state and apply it. Returns the refreshed payment."""
    if simulator_enabled():
        payment.refresh_from_db()
        return payment
    try:
        data = paystack.verify_transaction(payment.reference)
    except paystack.PaystackError as exc:
        logger.info("Verify %s not conclusive: %s", payment.reference, exc)
        payment.refresh_from_db()
        return payment
    return apply_verification(payment.reference, data)


def apply_verification(reference, data):
    """Apply a Paystack verify payload. Idempotent: safe to call from callback, webhook and polling."""
    status = (data or {}).get("status")
    with transaction.atomic():
        payment = Payment.objects.select_for_update().get(reference=reference)
        if payment.fulfilled_at:
            return payment
        payment.raw_verify = data or {}
        payment.channel = (data or {}).get("channel") or ""
        payment.gateway_response = ((data or {}).get("gateway_response") or "")[:255]

        if status == "success":
            expected = to_pesewas(payment.amount_ghs)
            amount_ok = int((data or {}).get("amount") or -1) == expected
            currency_ok = (data or {}).get("currency") == payment.currency
            reference_ok = (data or {}).get("reference", reference) == reference
            if not (amount_ok and currency_ok and reference_ok):
                payment.status = Payment.Status.FAILED
                payment.gateway_response = "Amount or currency mismatch"
                payment.save()
                _mark_order_failed(payment)
                transaction.on_commit(lambda: _alert_mismatch(payment.reference, data))
                return payment
            payment.status = Payment.Status.SUCCESS
            payment.paid_at = parse_datetime((data or {}).get("paid_at") or "") or timezone.now()
            payment.fulfilled_at = timezone.now()
            payment.save()
            _fulfil(payment)
        elif status in ("failed", "abandoned", "reversed"):
            if payment.status != Payment.Status.SUCCESS:
                payment.status = Payment.Status.ABANDONED if status == "abandoned" else Payment.Status.FAILED
                payment.save()
                _mark_order_failed(payment)
        else:  # ongoing / pending / processing / queued
            payment.save()
    return payment


def simulate(reference, success):
    """Development simulator: run the real fulfilment code with a fake verify payload."""
    payment = Payment.objects.get(reference=reference)
    data = {
        "status": "success" if success else "failed",
        "reference": reference,
        "amount": to_pesewas(payment.amount_ghs),
        "currency": payment.currency,
        "channel": "mobile_money",
        "gateway_response": "Simulated approval" if success else "Simulated decline",
        "paid_at": timezone.now().isoformat(),
        "simulated": True,
    }
    return apply_verification(reference, data)


def _fulfil(payment):
    if payment.purpose == Payment.Purpose.TICKET:
        from apps.events.services import fulfil_ticket_order

        fulfil_ticket_order(payment)
    elif payment.purpose == Payment.Purpose.VOTE:
        from apps.contests.services import fulfil_vote_order

        fulfil_vote_order(payment)
    elif payment.purpose == Payment.Purpose.TIP:
        from .tips import fulfil_tip

        fulfil_tip(payment)


def _mark_order_failed(payment):
    from apps.contests.models import VoteOrder
    from apps.events.models import TicketOrder

    from .models import Tip

    TicketOrder.objects.filter(payment=payment, status=TicketOrder.Status.PENDING).update(status=TicketOrder.Status.FAILED)
    VoteOrder.objects.filter(payment=payment, status=VoteOrder.Status.PENDING).update(status=VoteOrder.Status.FAILED)
    Tip.objects.filter(payment=payment, status=Tip.Status.PENDING).update(status=Tip.Status.FAILED)


def _alert_mismatch(reference, data):
    logger.error("Payment %s amount/currency mismatch: %s", reference, data)
    try:
        mail_admins(f"Payment mismatch {reference}", f"Paystack returned:\n{data}", fail_silently=True)
    except Exception:  # noqa: BLE001
        pass


def result_url(payment):
    """Where to send the buyer once the payment is settled."""
    if payment.purpose == Payment.Purpose.TICKET and hasattr(payment, "ticket_order"):
        return payment.ticket_order.get_absolute_url()
    if payment.purpose == Payment.Purpose.VOTE and hasattr(payment, "vote_order"):
        order = payment.vote_order
        return reverse("contests:voted", args=[order.hunt.slug, payment.reference])
    if payment.purpose == Payment.Purpose.TIP and hasattr(payment, "tip"):
        return reverse("payments:support_thanks", args=[payment.reference])
    return reverse("core:home")
