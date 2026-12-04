from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from apps.core.utils import money, percent_of
from apps.notifications.arkesel import queue_sms
from apps.payments.models import LedgerEntry, Payment
from apps.payments.services import create_payment

from .models import Contestant, VoteOrder


def create_vote_order(hunt, contestant, votes, voter_name, voter_phone, user=None):
    """Server-side price: amount = votes x vote_price. Never trust the browser's total."""
    votes = int(votes)
    if not hunt.is_voting_open:
        raise ValidationError("Voting for this talent hunt is closed.")
    if contestant.hunt_id != hunt.pk or contestant.status != Contestant.Status.ACTIVE:
        raise ValidationError("That contestant can't receive votes.")
    if votes < 1:
        raise ValidationError("Choose at least 1 vote.")
    if votes > hunt.max_votes_per_payment:
        raise ValidationError(f"You can buy up to {hunt.max_votes_per_payment} votes in one payment.")
    amount = money(hunt.vote_price_ghs * votes)
    with transaction.atomic():
        payment = create_payment(Payment.Purpose.VOTE, amount, "", voter_phone, user)
        order = VoteOrder.objects.create(
            reference=payment.reference,
            hunt=hunt,
            contestant=contestant,
            votes=votes,
            amount_ghs=amount,
            voter_name=voter_name,
            voter_phone=voter_phone,
            user=user if user is not None and user.is_authenticated else None,
            payment=payment,
        )
    return order


def fulfil_vote_order(payment):
    """Called inside the payment lock. Votes count only now, after a verified payment."""
    order = VoteOrder.objects.select_for_update().select_related("hunt", "contestant__artist").get(payment=payment)
    if order.status == VoteOrder.Status.PAID:
        return order
    order.status = VoteOrder.Status.PAID
    order.paid_at = payment.paid_at or timezone.now()
    order.save(update_fields=["status", "paid_at"])
    Contestant.objects.filter(pk=order.contestant_id).update(vote_total=F("vote_total") + order.votes)
    share = percent_of(payment.amount_ghs, order.hunt.contestant_share_percent)
    if share > 0:
        LedgerEntry.objects.create(
            artist=order.contestant.artist,
            amount_ghs=share,
            kind=LedgerEntry.Kind.VOTE_SHARE,
            description=f"{order.votes} votes in {order.hunt.title}"[:200],
            payment=payment,
        )
    queue_sms(
        order.voter_phone,
        f"Stunnin: {order.votes} vote{'s' if order.votes != 1 else ''} for {order.contestant.artist.stage_name[:30]} "
        f"in {order.hunt.title[:40]} counted. Thank you!",
        "vote_paid",
    )
    return order
