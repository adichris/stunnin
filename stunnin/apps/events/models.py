import secrets
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.db.models import Q, Sum
from django.urls import reverse
from django.utils import timezone

from apps.core.media import RandomPath
from apps.core.models import config
from apps.core.utils import crockford, unique_slug


class EventQuerySet(models.QuerySet):
    def published(self):
        return self.filter(status=Event.Status.PUBLISHED)

    def upcoming(self):
        return self.published().filter(ends_at__gte=timezone.now()).order_by("starts_at")


class Event(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"
        CANCELLED = "cancelled", "Cancelled"
        ENDED = "ended", "Ended"

    title = models.CharField(max_length=140)
    slug = models.SlugField(max_length=150, unique=True, blank=True)
    description = models.TextField(blank=True)
    poster = models.ImageField(upload_to=RandomPath("posters"), blank=True)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    venue_name = models.CharField(max_length=140)
    venue_address = models.CharField(max_length=200, blank=True)
    city = models.CharField(max_length=80)
    gps_address = models.CharField("Ghana Post GPS address", max_length=20, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT, db_index=True)
    is_featured = models.BooleanField(default=False)
    lineup = models.ManyToManyField("catalog.Artist", blank=True, related_name="events")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = EventQuerySet.as_manager()

    class Meta:
        ordering = ["starts_at"]

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = unique_slug(Event, self.title, exclude_pk=self.pk)
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("events:detail", args=[self.slug])

    @property
    def is_on_sale(self):
        return self.status == self.Status.PUBLISHED and self.ends_at > timezone.now()

    def tickets_sold(self):
        return Ticket.objects.filter(order__event=self, order__status=TicketOrder.Status.PAID).count()

    def tickets_admitted(self):
        return Ticket.objects.filter(order__event=self, order__status=TicketOrder.Status.PAID, checked_in_at__isnull=False).count()


class TicketType(models.Model):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="ticket_types")
    name = models.CharField(max_length=80)
    description = models.CharField(max_length=200, blank=True)
    price_ghs = models.DecimalField(max_digits=10, decimal_places=2)
    quantity = models.PositiveIntegerField()
    max_per_order = models.PositiveSmallIntegerField(default=10)
    sales_start = models.DateTimeField(null=True, blank=True)
    sales_end = models.DateTimeField(null=True, blank=True)
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "price_ghs"]

    def __str__(self):
        return f"{self.event}: {self.name}"

    def available(self, now=None):
        """Seats left = quantity - paid seats - seats held by recent pending orders."""
        now = now or timezone.now()
        cutoff = now - timedelta(minutes=config().ticket_reservation_minutes)
        taken = (
            TicketOrderItem.objects.filter(ticket_type=self)
            .filter(
                Q(order__status=TicketOrder.Status.PAID)
                | Q(order__status=TicketOrder.Status.PENDING, order__created_at__gte=cutoff)
            )
            .aggregate(n=Sum("quantity"))["n"]
            or 0
        )
        return max(self.quantity - taken, 0)

    def on_sale(self, now=None):
        now = now or timezone.now()
        if self.sales_start and now < self.sales_start:
            return False
        if self.sales_end and now > self.sales_end:
            return False
        return self.event.is_on_sale


class TicketOrder(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Waiting for payment"
        PAID = "paid", "Paid"
        FAILED = "failed", "Payment failed"
        EXPIRED = "expired", "Expired"
        REFUNDED = "refunded", "Refunded"

    reference = models.CharField(max_length=40, unique=True)
    access_token = models.CharField(max_length=40, unique=True, editable=False)
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name="orders")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="ticket_orders")
    buyer_name = models.CharField(max_length=120)
    buyer_phone = models.CharField(max_length=12)
    buyer_email = models.EmailField(blank=True)
    total_ghs = models.DecimalField(max_digits=10, decimal_places=2)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    payment = models.OneToOneField("payments.Payment", null=True, blank=True, on_delete=models.SET_NULL, related_name="ticket_order")
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.reference

    def save(self, *args, **kwargs):
        if not self.access_token:
            self.access_token = secrets.token_urlsafe(18)
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("events:order", args=[self.access_token])

    @property
    def ticket_count(self):
        return sum(item.quantity for item in self.items.all())


class TicketOrderItem(models.Model):
    order = models.ForeignKey(TicketOrder, on_delete=models.CASCADE, related_name="items")
    ticket_type = models.ForeignKey(TicketType, on_delete=models.PROTECT, related_name="order_items")
    quantity = models.PositiveSmallIntegerField()
    unit_price_ghs = models.DecimalField(max_digits=10, decimal_places=2)

    @property
    def line_total(self):
        return self.unit_price_ghs * self.quantity


def new_ticket_code():
    return "STN-" + crockford(8)


class Ticket(models.Model):
    order = models.ForeignKey(TicketOrder, on_delete=models.CASCADE, related_name="tickets")
    ticket_type = models.ForeignKey(TicketType, on_delete=models.PROTECT, related_name="tickets")
    code = models.CharField(max_length=20, unique=True, default=new_ticket_code)
    checked_in_at = models.DateTimeField(null=True, blank=True)
    checked_in_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        permissions = [("check_in_tickets", "Can check in tickets at the door")]

    def __str__(self):
        return self.code
