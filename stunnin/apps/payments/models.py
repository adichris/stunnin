from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import Sum


class Payment(models.Model):
    class Purpose(models.TextChoices):
        TICKET = "ticket", "Tickets"
        VOTE = "vote", "Votes"
        TIP = "tip", "Support"

    class Status(models.TextChoices):
        INITIALIZED = "initialized", "Waiting for payment"
        SUCCESS = "success", "Paid"
        FAILED = "failed", "Failed"
        ABANDONED = "abandoned", "Abandoned"

    reference = models.CharField(max_length=40, unique=True)
    purpose = models.CharField(max_length=10, choices=Purpose.choices, db_index=True)
    amount_ghs = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=3, default="GHS")
    email = models.EmailField()
    phone = models.CharField(max_length=12, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="payments")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.INITIALIZED, db_index=True)
    paystack_access_code = models.CharField(max_length=100, blank=True)
    authorization_url = models.URLField(max_length=500, blank=True)
    channel = models.CharField(max_length=30, blank=True)
    gateway_response = models.CharField(max_length=255, blank=True)
    raw_verify = models.JSONField(default=dict, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    fulfilled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.reference


class Tip(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Waiting for payment"
        PAID = "paid", "Paid"
        FAILED = "failed", "Payment failed"

    artist = models.ForeignKey("catalog.Artist", on_delete=models.PROTECT, related_name="tips")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="tips")
    supporter_name = models.CharField(max_length=120)
    supporter_phone = models.CharField(max_length=12)
    amount_ghs = models.DecimalField(max_digits=10, decimal_places=2)
    message = models.CharField(max_length=200, blank=True)
    is_anonymous = models.BooleanField(default=False)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    payment = models.OneToOneField(Payment, null=True, blank=True, on_delete=models.SET_NULL, related_name="tip")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def public_name(self):
        return "Someone" if self.is_anonymous else self.supporter_name


class LedgerEntry(models.Model):
    """Append-only. An artist's balance is the sum of their entries."""

    class Kind(models.TextChoices):
        TIP = "tip", "Support"
        VOTE_SHARE = "vote_share", "Vote share"
        TICKET_SHARE = "ticket_share", "Ticket share"
        PAYOUT = "payout", "Payout"
        PAYOUT_REVERSAL = "payout_reversal", "Payout returned"
        ADJUSTMENT = "adjustment", "Adjustment"

    artist = models.ForeignKey("catalog.Artist", on_delete=models.PROTECT, related_name="ledger")
    amount_ghs = models.DecimalField(max_digits=10, decimal_places=2)
    kind = models.CharField(max_length=16, choices=Kind.choices)
    description = models.CharField(max_length=200, blank=True)
    payment = models.ForeignKey(Payment, null=True, blank=True, on_delete=models.PROTECT, related_name="ledger_entries")
    payout = models.ForeignKey("Payout", null=True, blank=True, on_delete=models.PROTECT, related_name="ledger_entries")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name_plural = "ledger entries"

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValueError("Ledger entries are append-only. Add an adjustment instead.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Ledger entries are append-only.")

    @staticmethod
    def balance_for(artist):
        return LedgerEntry.objects.filter(artist=artist).aggregate(s=Sum("amount_ghs"))["s"] or Decimal("0.00")


class Payout(models.Model):
    class Status(models.TextChoices):
        REQUESTED = "requested", "Requested"
        APPROVED = "approved", "Approved"
        PROCESSING = "processing", "Sending"
        PAID = "paid", "Paid"
        FAILED = "failed", "Failed"
        REVERSED = "reversed", "Reversed"
        REJECTED = "rejected", "Rejected"

    OPEN_STATUSES = (Status.REQUESTED, Status.APPROVED, Status.PROCESSING)

    artist = models.ForeignKey("catalog.Artist", on_delete=models.PROTECT, related_name="payouts")
    amount_ghs = models.DecimalField(max_digits=10, decimal_places=2)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.REQUESTED, db_index=True)
    reference = models.CharField(max_length=40, unique=True)
    recipient_code = models.CharField(max_length=60, blank=True)
    network = models.CharField(max_length=3, blank=True)
    number = models.CharField(max_length=12, blank=True)
    account_name = models.CharField(max_length=120, blank=True)
    paystack_transfer_code = models.CharField(max_length=60, blank=True)
    failure_reason = models.CharField(max_length=255, blank=True)
    requested_at = models.DateTimeField(auto_now_add=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    note = models.TextField(blank=True)

    class Meta:
        ordering = ["-requested_at"]

    def __str__(self):
        return f"{self.reference} GHS {self.amount_ghs}"
