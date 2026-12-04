from decimal import Decimal

from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils import timezone

from apps.core.media import RandomPath
from apps.core.utils import unique_slug


class TalentHunt(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        OPEN = "open", "Open for votes"
        CLOSED = "closed", "Voting closed"
        RESULTS = "results", "Results out"

    title = models.CharField(max_length=140)
    slug = models.SlugField(max_length=150, unique=True, blank=True)
    description = models.TextField(blank=True)
    rules = models.TextField(blank=True)
    banner = models.ImageField(upload_to=RandomPath("hunts"), blank=True)
    sponsor_name = models.CharField(max_length=120, blank=True)
    sponsor_logo = models.ImageField(upload_to=RandomPath("sponsors"), blank=True)
    vote_price_ghs = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("1.00"))
    max_votes_per_payment = models.PositiveIntegerField(default=500)
    opens_at = models.DateTimeField()
    closes_at = models.DateTimeField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT, db_index=True)
    show_live_tally = models.BooleanField(default=True)
    contestant_share_percent = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("20"))
    prize_description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-opens_at"]

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = unique_slug(TalentHunt, self.title, exclude_pk=self.pk)
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("contests:detail", args=[self.slug])

    @property
    def is_voting_open(self):
        now = timezone.now()
        return self.status == self.Status.OPEN and self.opens_at <= now < self.closes_at

    @property
    def tally_visible(self):
        return self.show_live_tally or self.status == self.Status.RESULTS

    @property
    def live_polling(self):
        return self.is_voting_open and self.show_live_tally

    def active_contestants(self):
        return self.contestants.filter(status=Contestant.Status.ACTIVE).select_related("artist", "entry_track", "entry_video")


class Contestant(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        WITHDRAWN = "withdrawn", "Withdrawn"
        DISQUALIFIED = "disqualified", "Disqualified"

    hunt = models.ForeignKey(TalentHunt, on_delete=models.CASCADE, related_name="contestants")
    artist = models.ForeignKey("catalog.Artist", on_delete=models.PROTECT, related_name="contests")
    entry_track = models.ForeignKey("catalog.Track", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    entry_video = models.ForeignKey("catalog.Video", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    number = models.PositiveSmallIntegerField(help_text="Unique in this hunt. Reserved for USSD voting.")
    status = models.CharField(max_length=14, choices=Status.choices, default=Status.ACTIVE)
    vote_total = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["number"]
        constraints = [models.UniqueConstraint(fields=["hunt", "number"], name="unique_contestant_number")]

    def __str__(self):
        return f"#{self.number} {self.artist}"


class VoteOrder(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Waiting for payment"
        PAID = "paid", "Paid"
        FAILED = "failed", "Payment failed"
        EXPIRED = "expired", "Expired"

    reference = models.CharField(max_length=40, unique=True)
    hunt = models.ForeignKey(TalentHunt, on_delete=models.PROTECT, related_name="vote_orders")
    contestant = models.ForeignKey(Contestant, on_delete=models.PROTECT, related_name="vote_orders")
    votes = models.PositiveIntegerField()
    amount_ghs = models.DecimalField(max_digits=10, decimal_places=2)
    voter_name = models.CharField(max_length=120)
    voter_phone = models.CharField(max_length=12)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="vote_orders")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    payment = models.OneToOneField("payments.Payment", null=True, blank=True, on_delete=models.SET_NULL, related_name="vote_order")
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.reference
