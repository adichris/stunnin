from django import forms
from django.contrib import admin

from apps.core.media import ImageSpecFormMixin
from apps.core.models import config

from .models import Contestant, TalentHunt, VoteOrder


class TalentHuntAdminForm(ImageSpecFormMixin, forms.ModelForm):
    image_specs = {"banner": [("banner", "width", 1600)], "sponsor_logo": [("sponsor_logo", "width", 600)]}

    class Meta:
        model = TalentHunt
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.instance.pk:
            self.fields["contestant_share_percent"].initial = config().default_contestant_share_percent


class ContestantInline(admin.TabularInline):
    model = Contestant
    extra = 1
    raw_id_fields = ("artist", "entry_track", "entry_video")
    readonly_fields = ("vote_total",)


@admin.register(TalentHunt)
class TalentHuntAdmin(admin.ModelAdmin):
    form = TalentHuntAdminForm
    list_display = ("title", "status", "opens_at", "closes_at", "vote_price_ghs", "show_live_tally", "contestant_share_percent")
    list_filter = ("status",)
    search_fields = ("title", "sponsor_name")
    inlines = [ContestantInline]


@admin.register(VoteOrder)
class VoteOrderAdmin(admin.ModelAdmin):
    list_display = ("reference", "hunt", "contestant", "votes", "amount_ghs", "voter_phone", "status", "paid_at")
    list_filter = ("status", "hunt")
    search_fields = ("reference", "voter_name", "voter_phone")
    readonly_fields = ("reference", "hunt", "contestant", "votes", "amount_ghs", "payment", "paid_at")
