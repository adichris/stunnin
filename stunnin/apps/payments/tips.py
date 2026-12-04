from apps.core.models import config

from apps.core.utils import percent_of
from apps.notifications.arkesel import queue_sms

from .models import LedgerEntry, Tip


def fulfil_tip(payment):
    """Called inside the payment lock. Credits the artist's share of the tip."""
    tip = Tip.objects.select_for_update().select_related("artist").get(payment=payment)
    if tip.status == Tip.Status.PAID:
        return
    tip.status = Tip.Status.PAID
    tip.save(update_fields=["status"])
    share = percent_of(payment.amount_ghs, config().tip_artist_share_percent)
    LedgerEntry.objects.create(
        artist=tip.artist,
        amount_ghs=share,
        kind=LedgerEntry.Kind.TIP,
        description=f"Support from {tip.public_name}",
        payment=payment,
    )
    note = f' "{tip.message[:40]}"' if tip.message else ""
    queue_sms(
        tip.artist.contact_phone,
        f"Stunnin: {tip.public_name} sent you GHS {payment.amount_ghs} support.{note} GHS {share} added to your balance.",
        "tip_received",
    )
