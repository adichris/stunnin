import json
import logging
from decimal import Decimal

from django import forms
from django.conf import settings
from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.catalog.models import Artist
from apps.core.phone import GhanaPhoneField
from apps.core.ratelimit import client_ip, hit, ratelimit
from apps.core.utils import hx_redirect

from . import paystack
from .models import Payment, Tip
from .payouts import handle_transfer_event
from .services import (apply_verification, create_payment, initialize, result_url, simulate, simulator_enabled,
                       verify_and_apply)

logger = logging.getLogger("stunnin.payments")

TIP_PRESETS = [Decimal("5"), Decimal("10"), Decimal("20"), Decimal("50")]


def start_checkout(request, payment, error_redirect, metadata=None):
    """Initialise with Paystack and send the buyer to the checkout page (HX-Redirect for HTMX)."""
    try:
        url = initialize(payment, metadata)
    except paystack.PaystackError as exc:
        logger.warning("Initialise %s failed: %s", payment.reference, exc)
        Payment.objects.filter(pk=payment.pk).update(status=Payment.Status.FAILED, gateway_response=str(exc)[:255])
        from .services import _mark_order_failed

        _mark_order_failed(payment)
        messages.error(request, "We couldn't reach the payment service. Nothing was charged. Please try again in a minute.")
        return redirect(error_redirect)
    return hx_redirect(request, url)


def callback(request):
    reference = request.GET.get("reference") or request.GET.get("trxref")
    payment = get_object_or_404(Payment, reference=reference)
    payment = verify_and_apply(payment)
    if payment.status == Payment.Status.SUCCESS:
        return redirect(result_url(payment))
    if payment.status in (Payment.Status.FAILED, Payment.Status.ABANDONED):
        return render(request, "payments/failed.html", {"payment": payment, "back": result_back_url(payment)})
    return redirect("payments:pending", reference=payment.reference)


def result_back_url(payment):
    if hasattr(payment, "ticket_order"):
        return payment.ticket_order.event.get_absolute_url()
    if hasattr(payment, "vote_order"):
        return payment.vote_order.hunt.get_absolute_url()
    if hasattr(payment, "tip"):
        return payment.tip.artist.get_absolute_url()
    return "/"


def pending(request, reference):
    payment = get_object_or_404(Payment, reference=reference)
    if payment.status == Payment.Status.SUCCESS:
        return redirect(result_url(payment))
    return render(request, "payments/pending.html", _pending_context(payment))


def _pending_context(payment):
    age = (timezone.now() - payment.created_at).total_seconds()
    return {
        "payment": payment,
        "polling": payment.status == Payment.Status.INITIALIZED and age < settings.PAYMENT_PENDING_POLL_SECONDS + 600,
        "back": result_back_url(payment),
        "timed_out": False,
    }


def pending_check(request, reference):
    """HTMX poll every 5 s for up to 2 minutes from when the waiting page opened."""
    payment = get_object_or_404(Payment, reference=reference)
    if payment.status == Payment.Status.INITIALIZED and not hit(f"verify:{reference}", 30, 300):
        payment = verify_and_apply(payment)
    if payment.status == Payment.Status.SUCCESS:
        response = HttpResponse(status=204)
        response["HX-Redirect"] = result_url(payment)
        return response
    context = _pending_context(payment)
    try:
        polls = int(request.GET.get("n", "0")) + 1
    except ValueError:
        polls = 1
    context["n"] = polls
    if polls * 5 >= settings.PAYMENT_PENDING_POLL_SECONDS:
        context["polling"] = False
        context["timed_out"] = payment.status == Payment.Status.INITIALIZED
    return render(request, "payments/partials/pending_status.html", context)


@csrf_exempt
@require_POST
def webhook(request):
    raw = request.body
    if not paystack.verify_webhook(raw, request.headers.get("x-paystack-signature", "")):
        return HttpResponse(status=401)
    try:
        payload = json.loads(raw)
    except ValueError:
        return HttpResponse(status=400)
    event = payload.get("event", "")
    data = payload.get("data") or {}
    try:
        if event == "charge.success":
            reference = data.get("reference")
            if reference and Payment.objects.filter(reference=reference).exists():
                verified = paystack.verify_transaction(reference)  # never trust the webhook body alone
                apply_verification(reference, verified)
        elif event in ("transfer.success", "transfer.failed", "transfer.reversed"):
            handle_transfer_event(event, data)
    except paystack.PaystackError as exc:
        logger.warning("Webhook %s: verify failed (%s); Paystack will retry", event, exc)
        return HttpResponse(status=502)
    return HttpResponse(status=200)


def simulate_view(request, reference):
    if not simulator_enabled():
        raise Http404
    payment = get_object_or_404(Payment, reference=reference)
    if request.method == "POST":
        payment = simulate(reference, success=request.POST.get("outcome") == "pay")
        if payment.status == Payment.Status.SUCCESS:
            return redirect(result_url(payment))
        return render(request, "payments/failed.html", {"payment": payment, "back": result_back_url(payment)})
    return render(request, "payments/simulate.html", {"payment": payment})


class SupportForm(forms.Form):
    amount = forms.DecimalField(label="Amount (GHS)", min_value=Decimal("1"), max_value=Decimal("5000"), decimal_places=2,
                                widget=forms.NumberInput(attrs={"inputmode": "decimal", "step": "1"}))
    supporter_name = forms.CharField(label="Your name", max_length=120)
    supporter_phone = GhanaPhoneField(label="Mobile Money number")
    message = forms.CharField(label="Message to the artist (optional)", max_length=200, required=False)
    is_anonymous = forms.BooleanField(label="Don't show my name to the artist", required=False)


def _payment_key(request):
    return client_ip(request)


@ratelimit("pay-init", limit=20, period=3600, key=_payment_key)
def support(request, slug):
    artist = get_object_or_404(Artist.objects.public(), slug=slug)
    initial = {"amount": Decimal("10")}
    if request.user.is_authenticated:
        initial.update({"supporter_name": request.user.name, "supporter_phone": request.user.phone})
    form = SupportForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        from django.db import transaction

        with transaction.atomic():
            payment = create_payment(Payment.Purpose.TIP, data["amount"], "", data["supporter_phone"], request.user)
            Tip.objects.create(
                artist=artist,
                user=request.user if request.user.is_authenticated else None,
                supporter_name=data["supporter_name"],
                supporter_phone=data["supporter_phone"],
                amount_ghs=payment.amount_ghs,
                message=data["message"],
                is_anonymous=data["is_anonymous"],
                payment=payment,
            )
        return start_checkout(request, payment, artist.get_absolute_url(), {"artist": artist.slug})
    return render(request, "payments/support.html", {"artist": artist, "form": form, "presets": TIP_PRESETS})


def support_thanks(request, reference):
    payment = get_object_or_404(Payment, reference=reference, purpose=Payment.Purpose.TIP)
    tip = get_object_or_404(Tip.objects.select_related("artist"), payment=payment)
    return render(request, "payments/support_thanks.html", {"tip": tip, "payment": payment})
