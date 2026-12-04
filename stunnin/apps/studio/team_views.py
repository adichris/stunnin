import csv
from datetime import timedelta

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Count, Q, Sum
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.catalog.models import Artist, ContentReport, ProcessingStatus, ReviewStatus, Track, Video
from apps.core.signing import signed_video_url
from apps.events.models import Event, TicketOrder
from apps.events.services import CheckInResult, check_in
from apps.notifications.arkesel import queue_sms
from apps.payments.models import Payment, Payout
from apps.payments.payouts import approve_and_send, mark_paid_manually, reject_payout

from .decorators import check_in_required, staff_required
from .forms import ReviewForm


@staff_required
def review_queue(request):
    context = {
        "artists": Artist.objects.filter(status=Artist.Status.PENDING).select_related("user").prefetch_related("genres"),
        "tracks": Track.objects.filter(status=ReviewStatus.PENDING).select_related("artist"),
        "videos": Video.objects.filter(status=ReviewStatus.PENDING).select_related("artist"),
        "open_reports": ContentReport.objects.filter(status=ContentReport.Status.OPEN).count(),
        "open_payouts": Payout.objects.filter(status=Payout.Status.REQUESTED).count(),
    }
    for video in context["videos"]:
        video.preview_src = signed_video_url(video) if video.video_file else ""
    return render(request, "team/review_queue.html", context)


REVIEW_MODELS = {"artist": Artist, "track": Track, "video": Video}


@staff_required
@require_POST
def review_decide(request, kind, pk):
    model = REVIEW_MODELS.get(kind)
    if model is None:
        raise Http404
    obj = get_object_or_404(model, pk=pk)
    form = ReviewForm(request.POST)
    error = ""
    if form.is_valid():
        approve = form.cleaned_data["decision"] == "approve"
        note = form.cleaned_data["note"]
        if approve and kind in ("track", "video") and obj.processing_status != ProcessingStatus.READY:
            error = "This file hasn't finished processing yet. Try again in a minute."
        else:
            obj.status = (Artist.Status.APPROVED if kind == "artist" else ReviewStatus.APPROVED) if approve else (
                Artist.Status.REJECTED if kind == "artist" else ReviewStatus.REJECTED
            )
            obj.review_note = note
            obj.approved_by = request.user
            obj.approved_at = timezone.now()
            obj.save()
            _notify_review(kind, obj, approve, note)
    else:
        error = " ".join(e for errs in form.errors.values() for e in errs)
    context = {"kind": kind, "obj": obj, "error": error, "done": not error}
    if request.htmx:
        return render(request, "team/partials/review_result.html", context)
    if error:
        messages.error(request, error)
    return redirect("team:review")


def _notify_review(kind, obj, approved, note):
    artist = obj if kind == "artist" else obj.artist
    if artist is None:
        return
    if kind == "artist":
        text = (
            "Stunnin: welcome! Your artist profile is approved. Log in to your studio and upload your music."
            if approved else f"Stunnin: your artist application needs changes: {note[:90]}. Update it in your studio."
        )
        purpose = "artist_approved" if approved else "artist_changes"
    else:
        label = "song" if kind == "track" else "video"
        text = (
            f"Stunnin: your {label} “{obj.title[:40]}” is now live. Share it with your fans!"
            if approved else f"Stunnin: your {label} “{obj.title[:30]}” needs changes: {note[:70]}"
        )
        purpose = f"{kind}_approved" if approved else f"{kind}_changes"
    queue_sms(artist.contact_phone, text, purpose)


@staff_required
def reports(request):
    items = ContentReport.objects.filter(status=ContentReport.Status.OPEN).select_related("reporter")
    for report in items:
        report.target = report.get_object()
    handled = ContentReport.objects.exclude(status=ContentReport.Status.OPEN)[:20]
    return render(request, "team/reports.html", {"reports": items, "handled": handled})


@staff_required
@require_POST
def report_action(request, pk):
    report = get_object_or_404(ContentReport, pk=pk, status=ContentReport.Status.OPEN)
    action = request.POST.get("action")
    if action == "hide":
        target = report.get_object()
        if target is not None:
            if report.content_kind == "artist":
                target.status = Artist.Status.SUSPENDED
            else:
                target.status = ReviewStatus.REJECTED
            target.review_note = f"Hidden after a report ({report.get_reason_display()})."
            target.save()
        report.status = ContentReport.Status.ACTIONED
    elif action == "dismiss":
        report.status = ContentReport.Status.DISMISSED
    else:
        raise Http404
    report.handled_by = request.user
    report.handled_at = timezone.now()
    report.save()
    messages.success(request, "Content hidden." if action == "hide" else "Report dismissed.")
    return redirect("team:reports")


@staff_required
def payouts(request):
    open_items = Payout.objects.filter(status__in=Payout.OPEN_STATUSES).select_related("artist", "approved_by").order_by("requested_at")
    recent = Payout.objects.exclude(status__in=Payout.OPEN_STATUSES).select_related("artist", "approved_by")[:30]
    return render(request, "team/payouts.html", {"open_payouts": open_items, "recent": recent, "now": timezone.now()})


@staff_required
@require_POST
def payout_action(request, pk):
    payout = get_object_or_404(Payout, pk=pk)
    action = request.POST.get("action")
    try:
        if action == "approve":
            payout = approve_and_send(payout, request.user)
            messages.success(request, f"Payout to {payout.artist} {'paid' if payout.status == 'paid' else 'sent to Paystack'}.")
        elif action == "reject":
            reason = request.POST.get("reason", "").strip()
            if not reason:
                raise ValidationError("Add a reason so the artist knows what to fix.")
            reject_payout(payout, request.user, reason)
            messages.success(request, "Payout rejected and the money returned to the artist's balance.")
        elif action == "mark_paid":
            note = request.POST.get("note", "").strip()
            if not note:
                raise ValidationError("Add a note, like the MoMo transaction ID.")
            mark_paid_manually(payout, request.user, note)
            messages.success(request, "Payout marked as paid.")
        else:
            raise Http404
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    return redirect("team:payouts")


def _totals(qs):
    rows = qs.values("purpose").annotate(total=Sum("amount_ghs"), n=Count("id"))
    out = {p: {"total": 0, "n": 0} for p in Payment.Purpose.values}
    for row in rows:
        out[row["purpose"]] = {"total": row["total"] or 0, "n": row["n"]}
    out["all"] = sum((v["total"] for v in out.values()), 0)
    return out


@staff_required
def sales(request):
    now = timezone.localtime()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = today_start.replace(day=1)
    paid = Payment.objects.filter(status=Payment.Status.SUCCESS)
    events = (
        Event.objects.exclude(status=Event.Status.DRAFT)
        .annotate(
            revenue=Sum("orders__total_ghs", filter=Q(orders__status=TicketOrder.Status.PAID)),
            orders_paid=Count("orders", filter=Q(orders__status=TicketOrder.Status.PAID)),
        )
        .order_by("-starts_at")[:20]
    )
    for event in events:
        event.sold = event.tickets_sold()
        event.admitted = event.tickets_admitted()
    return render(request, "team/sales.html", {
        "today": _totals(paid.filter(paid_at__gte=today_start)),
        "month": _totals(paid.filter(paid_at__gte=month_start)),
        "events": events,
    })


@staff_required
def orders_csv(request):
    orders = TicketOrder.objects.filter(status=TicketOrder.Status.PAID).select_related("event").prefetch_related("items__ticket_type")
    event_slug = request.GET.get("event")
    if event_slug:
        orders = orders.filter(event__slug=event_slug)
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="stunnin-orders-{timezone.localdate():%Y%m%d}.csv"'
    writer = csv.writer(response)
    writer.writerow(["Reference", "Event", "Buyer", "Phone", "Email", "Tickets", "Total (GHS)", "Paid at"])
    for order in orders:
        items = "; ".join(f"{i.quantity} x {i.ticket_type.name}" for i in order.items.all())
        writer.writerow([
            order.reference, order.event.title, order.buyer_name, order.buyer_phone, order.buyer_email, items,
            order.total_ghs, timezone.localtime(order.paid_at).strftime("%Y-%m-%d %H:%M") if order.paid_at else "",
        ])
    return response


@check_in_required
def check_in_events(request):
    window = timezone.now() - timedelta(days=1)
    events = Event.objects.published().filter(ends_at__gte=window).order_by("starts_at")
    return render(request, "team/check_in_events.html", {"events": events})


@check_in_required
def check_in_page(request, slug):
    event = get_object_or_404(Event, slug=slug)
    return render(request, "team/check_in.html", {"event": event, "sold": event.tickets_sold(), "admitted": event.tickets_admitted()})


@check_in_required
@require_POST
def check_in_scan(request, slug):
    event = get_object_or_404(Event, slug=slug)
    result = check_in(event, request.POST.get("code", ""), request.user)
    context = {
        "event": event,
        "result": result,
        "R": CheckInResult,
        "sold": event.tickets_sold(),
        "admitted": event.tickets_admitted(),
    }
    return render(request, "team/partials/check_in_result.html", context)


@staff_required
def site_settings(request):
    from django.conf import settings as dj_settings
    from django.core.exceptions import PermissionDenied

    from apps.core.models import SiteConfig

    from .forms import SiteConfigForm

    if not request.user.has_perm("core.change_siteconfig"):
        raise PermissionDenied
    form = SiteConfigForm(request.POST or None, instance=SiteConfig.load())
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        obj.updated_by = request.user
        obj.save()
        messages.success(request, "Settings saved. They apply straight away.")
        return redirect("team:settings")
    environment = [
        ("Paystack secret key", bool(dj_settings.PAYSTACK_SECRET_KEY)),
        ("Paystack public key", bool(dj_settings.PAYSTACK_PUBLIC_KEY)),
        ("Arkesel API key", bool(dj_settings.ARKESEL_API_KEY)),
        ("Email server", bool(dj_settings.EMAIL_HOST)),
        ("Payment simulator (development only)", bool(dj_settings.PAYMENTS_SIMULATOR and dj_settings.DEBUG)),
    ]
    return render(request, "team/settings.html", {"form": form, "environment": environment, "config_obj": form.instance})
