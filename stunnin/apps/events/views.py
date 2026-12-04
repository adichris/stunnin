import io
from datetime import UTC
import re

import qrcode
import qrcode.image.svg
from django import forms
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.safestring import mark_safe

from apps.core.phone import GhanaPhoneField
from apps.core.ratelimit import client_ip, ratelimit
from apps.core.utils import absolute_url
from apps.payments.views import start_checkout

from .models import Event, TicketOrder
from .services import create_ticket_order


def event_list(request):
    upcoming = Event.objects.upcoming().prefetch_related("ticket_types")
    past = Event.objects.filter(status__in=[Event.Status.PUBLISHED, Event.Status.ENDED], ends_at__lt=timezone.now()).order_by("-starts_at")[:6]
    return render(request, "events/event_list.html", {"events": upcoming, "past": past})


def _public_event(slug):
    event = get_object_or_404(Event, slug=slug)
    if event.status == Event.Status.DRAFT:
        raise Http404
    return event


def event_detail(request, slug):
    event = _public_event(slug)
    now = timezone.now()
    types = []
    for tt in event.ticket_types.all():
        tt.left = tt.available(now)
        tt.selling = tt.on_sale(now)
        tt.max_pick = min(tt.left, tt.max_per_order)
        tt.qty_range = range(0, tt.max_pick + 1)
        types.append(tt)
    return render(request, "events/event_detail.html", {
        "event": event,
        "ticket_types": types,
        "lineup": event.lineup.public(),
        "videos": event.videos.public()[:6],
    })


class BuyerForm(forms.Form):
    buyer_name = forms.CharField(label="Your name", max_length=120, widget=forms.TextInput(attrs={"autocomplete": "name"}))
    buyer_phone = GhanaPhoneField(label="Mobile Money number", help_text="We'll text your tickets to this number.")
    buyer_email = forms.EmailField(label="Email (optional)", required=False)


def _quantities(data, event):
    out = {}
    for key, value in data.items():
        match = re.fullmatch(r"q_(\d+)", key)
        if match and value:
            try:
                qty = int(value)
            except ValueError:
                continue
            if qty > 0:
                out[int(match.group(1))] = min(qty, 100)
    valid = set(event.ticket_types.values_list("pk", flat=True))
    return {k: v for k, v in out.items() if k in valid}


@ratelimit("pay-init", limit=20, period=3600, key=client_ip)
def checkout(request, slug):
    event = _public_event(slug)
    if not event.is_on_sale:
        return redirect(event)
    source = request.POST if request.method == "POST" else request.GET
    quantities = _quantities(source, event)
    if not quantities:
        return redirect(event)
    types = {tt.pk: tt for tt in event.ticket_types.filter(pk__in=quantities)}
    lines = [(types[pk], qty, types[pk].price_ghs * qty) for pk, qty in quantities.items()]
    total = sum(line[2] for line in lines)
    initial = {}
    if request.user.is_authenticated:
        initial = {"buyer_name": request.user.name, "buyer_phone": request.user.phone, "buyer_email": request.user.email or ""}
    form = BuyerForm(request.POST or None, initial=initial)
    error = ""
    if request.method == "POST" and form.is_valid():
        try:
            order = create_ticket_order(
                event, quantities, form.cleaned_data["buyer_name"], form.cleaned_data["buyer_phone"],
                form.cleaned_data["buyer_email"], request.user,
            )
        except ValidationError as exc:
            error = exc.messages[0]
        else:
            return start_checkout(request, order.payment, event.get_absolute_url(), {"event": event.slug})
    return render(request, "events/checkout.html", {
        "event": event, "lines": lines, "total": total, "form": form, "quantities": quantities, "error": error,
    })


def qr_svg(data):
    img = qrcode.make(data, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2)
    buf = io.BytesIO()
    img.save(buf)
    svg = buf.getvalue().decode()
    svg = re.sub(r"<\?xml[^>]*\?>", "", svg).strip()
    return mark_safe(svg.replace("<svg ", '<svg role="img" aria-label="QR code" ', 1))


def order_detail(request, token):
    order = get_object_or_404(TicketOrder.objects.select_related("event"), access_token=token)
    tickets = list(order.tickets.select_related("ticket_type"))
    for ticket in tickets:
        ticket.qr = qr_svg(ticket.code)
    return render(request, "events/order_detail.html", {"order": order, "event": order.event, "tickets": tickets})


def _ics_escape(text):
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def order_calendar(request, token):
    order = get_object_or_404(TicketOrder.objects.select_related("event"), access_token=token, status=TicketOrder.Status.PAID)
    event = order.event
    fmt = "%Y%m%dT%H%M%SZ"

    location = ", ".join(x for x in [event.venue_name, event.venue_address, event.city, event.gps_address] if x)
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Stunnin//Tickets//EN", "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:{order.reference}@stunnin",
        f"DTSTAMP:{timezone.now().astimezone(UTC).strftime(fmt)}",
        f"DTSTART:{event.starts_at.astimezone(UTC).strftime(fmt)}",
        f"DTEND:{event.ends_at.astimezone(UTC).strftime(fmt)}",
        f"SUMMARY:{_ics_escape(event.title)}",
        f"LOCATION:{_ics_escape(location)}",
        f"DESCRIPTION:{_ics_escape('Your tickets: ' + absolute_url(order.get_absolute_url()))}",
        f"URL:{absolute_url(event.get_absolute_url())}",
        "END:VEVENT", "END:VCALENDAR",
    ]
    response = HttpResponse("\r\n".join(lines) + "\r\n", content_type="text/calendar; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{event.slug}.ics"'
    return response
