from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.contests.models import VoteOrder
from apps.events.services import expire_pending_orders
from apps.payments.models import Payment, Tip


class Command(BaseCommand):
    help = "Release ticket reservations older than the reservation window and expire stale vote/tip orders."

    def handle(self, *args, **options):
        n = expire_pending_orders()
        cutoff = timezone.now() - timedelta(hours=2)
        stale = Payment.objects.filter(status=Payment.Status.INITIALIZED, created_at__lt=cutoff)
        votes = VoteOrder.objects.filter(status=VoteOrder.Status.PENDING, payment__in=stale).update(status=VoteOrder.Status.EXPIRED)
        tips = Tip.objects.filter(status=Tip.Status.PENDING, payment__in=stale).update(status=Tip.Status.FAILED)
        stale.update(status=Payment.Status.ABANDONED)
        self.stdout.write(f"Expired {n} ticket order(s), {votes} vote order(s), {tips} support payment(s).")
