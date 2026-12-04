from django import forms
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, render

from apps.core.phone import GhanaPhoneField
from apps.core.ratelimit import client_ip, ratelimit
from apps.payments.views import start_checkout

from .models import Contestant, TalentHunt, VoteOrder
from .services import create_vote_order


def hunt_list(request):
    hunts = TalentHunt.objects.exclude(status=TalentHunt.Status.DRAFT)
    return render(request, "contests/hunt_list.html", {"hunts": hunts})


def _hunt(slug):
    hunt = get_object_or_404(TalentHunt, slug=slug)
    if hunt.status == TalentHunt.Status.DRAFT:
        raise Http404
    return hunt


def _ranked(hunt):
    contestants = list(hunt.active_contestants())
    total = sum(c.vote_total for c in contestants) or 1
    for c in contestants:
        c.share = round(c.vote_total * 100 / total, 1)
    return sorted(contestants, key=lambda c: (-c.vote_total, c.number))


def hunt_detail(request, slug):
    hunt = _hunt(slug)
    return render(request, "contests/hunt_detail.html", {
        "hunt": hunt,
        "contestants": hunt.active_contestants(),
        "ranked": _ranked(hunt) if hunt.tally_visible else [],
    })


def tally(request, slug):
    hunt = _hunt(slug)
    if not hunt.tally_visible:
        raise Http404
    return render(request, "contests/partials/tally.html", {"hunt": hunt, "ranked": _ranked(hunt)})


class VoteForm(forms.Form):
    votes = forms.IntegerField(label="Number of votes", min_value=1, initial=10,
                               widget=forms.NumberInput(attrs={"inputmode": "numeric", "data-vote-count": ""}))
    voter_name = forms.CharField(label="Your name", max_length=120)
    voter_phone = GhanaPhoneField(label="Mobile Money number")

    def __init__(self, *args, hunt, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["votes"].max_value = hunt.max_votes_per_payment
        self.fields["votes"].widget.attrs["max"] = hunt.max_votes_per_payment
        self.fields["votes"].validators.append(_max_validator(hunt.max_votes_per_payment))


def _max_validator(limit):
    def check(value):
        if value > limit:
            raise ValidationError(f"You can buy up to {limit} votes in one payment.")
    return check


@ratelimit("pay-init", limit=20, period=3600, key=client_ip)
def vote(request, slug, number):
    hunt = _hunt(slug)
    contestant = get_object_or_404(Contestant.objects.select_related("artist", "entry_track"), hunt=hunt, number=number)
    initial = {}
    if request.user.is_authenticated:
        initial = {"voter_name": request.user.name, "voter_phone": request.user.phone}
    form = VoteForm(request.POST or None, hunt=hunt, initial=initial)
    error = ""
    if request.method == "POST" and form.is_valid():
        try:
            order = create_vote_order(
                hunt, contestant, form.cleaned_data["votes"], form.cleaned_data["voter_name"],
                form.cleaned_data["voter_phone"], request.user,
            )
        except ValidationError as exc:
            error = exc.messages[0]
        else:
            return start_checkout(request, order.payment, hunt.get_absolute_url(), {"hunt": hunt.slug, "contestant": contestant.number})
    return render(request, "contests/vote.html", {"hunt": hunt, "contestant": contestant, "form": form, "error": error})


def voted(request, slug, reference):
    hunt = _hunt(slug)
    order = get_object_or_404(VoteOrder.objects.select_related("contestant__artist"), hunt=hunt, reference=reference)
    return render(request, "contests/voted.html", {"hunt": hunt, "order": order})
