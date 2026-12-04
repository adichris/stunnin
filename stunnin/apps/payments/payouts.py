"""Artist payouts to Mobile Money via Paystack transfers."""

import logging
from decimal import Decimal


from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.catalog.models import Artist
from apps.core.models import config
from apps.core.utils import crockford, money, to_pesewas
from apps.notifications.arkesel import queue_sms

from . import paystack
from .models import LedgerEntry, Payout
from .services import simulator_enabled

logger = logging.getLogger("stunnin.payments")


def _reference():
    # Paystack transfer references: lowercase letters, digits, dashes; 16+ characters.
    return "stn-pay-" + crockford(14).lower()


def request_payout(artist, amount):
    amount = money(amount)
    minimum = config().payout_minimum_ghs
    with transaction.atomic():
        artist = Artist.objects.select_for_update().get(pk=artist.pk)
        if not artist.has_payout_details:
            raise ValidationError("Add your Mobile Money details first, then request a payout.")
        if amount < minimum:
            raise ValidationError(f"The minimum payout is GHS {minimum}.")
        if Payout.objects.filter(artist=artist, status__in=Payout.OPEN_STATUSES).exists():
            raise ValidationError("You already have a payout on the way. You can request another once it's paid.")
        balance = LedgerEntry.balance_for(artist)
        if amount > balance:
            raise ValidationError(f"You can request up to GHS {balance}.")
        network, number, name = artist.payout_destination()
        payout = Payout.objects.create(
            artist=artist, amount_ghs=amount, reference=_reference(), network=network, number=number, account_name=name,
        )
        LedgerEntry.objects.create(
            artist=artist, amount_ghs=-amount, kind=LedgerEntry.Kind.PAYOUT,
            description=f"Payout {payout.reference}", payout=payout,
        )
    return payout


def _reverse(payout, status, reason):
    """Return the money to the artist's balance. Caller holds the payout lock."""
    payout.status = status
    payout.failure_reason = reason[:255]
    payout.processed_at = timezone.now()
    payout.save()
    LedgerEntry.objects.create(
        artist=payout.artist, amount_ghs=payout.amount_ghs, kind=LedgerEntry.Kind.PAYOUT_REVERSAL,
        description=f"Payout {payout.reference} returned: {reason}"[:200], payout=payout,
    )
    queue_sms(
        payout.artist.contact_phone,
        f"Stunnin: your payout of GHS {payout.amount_ghs} didn't go through ({reason[:50]}). The money is back in your balance.",
        "payout_failed",
    )


def approve_and_send(payout, staff_user):
    """Create or reuse the transfer recipient and start the transfer. Returns the payout.

    Raises ValidationError with a readable message when Paystack refuses; the payout stays approved
    so the team can retry (Paystack de-duplicates transfers by reference).
    """
    with transaction.atomic():
        payout = Payout.objects.select_for_update().select_related("artist").get(pk=payout.pk)
        if payout.status not in (Payout.Status.REQUESTED, Payout.Status.APPROVED):
            raise ValidationError("This payout has already been handled.")
        payout.status = Payout.Status.APPROVED
        payout.approved_by = staff_user
        payout.approved_at = timezone.now()
        payout.save()

    if simulator_enabled():
        with transaction.atomic():
            Payout.objects.filter(pk=payout.pk).update(
                status=Payout.Status.PROCESSING, recipient_code="RCP_simulated", paystack_transfer_code="TRF_simulated"
            )
        handle_transfer_event("transfer.success", {"reference": payout.reference, "transfer_code": "TRF_simulated"})
        payout.refresh_from_db()
        return payout

    artist = payout.artist
    try:
        recipient = artist.paystack_recipient_code
        if not recipient:
            data = paystack.create_momo_recipient(payout.account_name, payout.number, payout.network)
            recipient = data["recipient_code"]
            Artist.objects.filter(pk=artist.pk).update(paystack_recipient_code=recipient)
        data = paystack.initiate_transfer(
            to_pesewas(payout.amount_ghs), recipient, payout.reference, f"Stunnin payout to {artist.stage_name}"
        )
    except paystack.PaystackError as exc:
        Payout.objects.filter(pk=payout.pk).update(failure_reason=str(exc)[:255])
        raise ValidationError(f"Paystack didn't accept the transfer: {exc}")

    with transaction.atomic():
        payout = Payout.objects.select_for_update().get(pk=payout.pk)
        payout.recipient_code = recipient
        payout.paystack_transfer_code = data.get("transfer_code", "")
        payout.failure_reason = ""
        if payout.status == Payout.Status.APPROVED:
            payout.status = Payout.Status.PROCESSING
        payout.save()
    if data.get("status") == "success":
        handle_transfer_event("transfer.success", {"reference": payout.reference, **data})
    elif data.get("status") == "otp":
        logger.error("Paystack asked for a transfer OTP. Turn OTP off in the Paystack dashboard.")
    payout.refresh_from_db()
    return payout


def handle_transfer_event(event, data):
    """Webhook: transfer.success / transfer.failed / transfer.reversed. Idempotent."""
    reference = (data or {}).get("reference")
    if not reference:
        return None
    with transaction.atomic():
        payout = Payout.objects.select_for_update().select_related("artist").filter(reference=reference).first()
        if payout is None:
            logger.warning("Transfer event for unknown payout %s", reference)
            return None
        if event == "transfer.success":
            if payout.status in (Payout.Status.PAID, Payout.Status.FAILED, Payout.Status.REVERSED, Payout.Status.REJECTED):
                return payout
            payout.status = Payout.Status.PAID
            payout.processed_at = timezone.now()
            payout.paystack_transfer_code = data.get("transfer_code") or payout.paystack_transfer_code
            payout.save()
            queue_sms(
                payout.artist.contact_phone,
                f"Stunnin: GHS {payout.amount_ghs} has been sent to your Mobile Money ({payout.number[-4:]}). Keep harnessing your talent!",
                "payout_paid",
            )
        elif event in ("transfer.failed", "transfer.reversed"):
            if payout.status in (Payout.Status.FAILED, Payout.Status.REVERSED, Payout.Status.REJECTED):
                return payout
            status = Payout.Status.REVERSED if event == "transfer.reversed" else Payout.Status.FAILED
            reason = data.get("reason") or data.get("gateway_response") or ("reversed" if status == Payout.Status.REVERSED else "transfer failed")
            _reverse(payout, status, str(reason))
    return payout


def reject_payout(payout, staff_user, reason):
    with transaction.atomic():
        payout = Payout.objects.select_for_update().select_related("artist").get(pk=payout.pk)
        if payout.status not in (Payout.Status.REQUESTED, Payout.Status.APPROVED):
            raise ValidationError("Only payouts that haven't been sent can be rejected.")
        payout.approved_by = staff_user
        payout.note = reason
        _reverse(payout, Payout.Status.REJECTED, reason or "rejected by the team")
    return payout


def mark_paid_manually(payout, staff_user, note):
    with transaction.atomic():
        payout = Payout.objects.select_for_update().select_related("artist").get(pk=payout.pk)
        if payout.status not in Payout.OPEN_STATUSES:
            raise ValidationError("This payout has already been handled.")
        payout.status = Payout.Status.PAID
        payout.approved_by = payout.approved_by or staff_user
        payout.approved_at = payout.approved_at or timezone.now()
        payout.processed_at = timezone.now()
        payout.note = note
        payout.save()
        queue_sms(
            payout.artist.contact_phone,
            f"Stunnin: your payout of GHS {payout.amount_ghs} has been paid.",
            "payout_paid",
        )
    return payout


def artist_balance(artist):
    return LedgerEntry.balance_for(artist) if artist else Decimal("0.00")
