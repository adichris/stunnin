from django.contrib import admin

from .models import LedgerEntry, Payment, Payout, Tip


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ("reference", "purpose", "amount_ghs", "status", "channel", "phone", "created_at", "paid_at", "fulfilled_at")
    list_filter = ("purpose", "status", "channel")
    search_fields = ("reference", "phone", "email")

    def get_readonly_fields(self, request, obj=None):
        return [f.name for f in Payment._meta.fields]

    def has_add_permission(self, request):
        return False


@admin.register(Tip)
class TipAdmin(admin.ModelAdmin):
    list_display = ("artist", "supporter_name", "amount_ghs", "status", "is_anonymous", "created_at")
    list_filter = ("status",)
    search_fields = ("artist__stage_name", "supporter_name", "supporter_phone")
    readonly_fields = ("payment",)


@admin.register(LedgerEntry)
class LedgerEntryAdmin(admin.ModelAdmin):
    """Append-only: add adjustments here, never edit or delete."""

    list_display = ("created_at", "artist", "kind", "amount_ghs", "description")
    list_filter = ("kind",)
    search_fields = ("artist__stage_name", "description")
    raw_id_fields = ("artist", "payment", "payout")

    def has_change_permission(self, request, obj=None):
        return obj is None

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Payout)
class PayoutAdmin(admin.ModelAdmin):
    list_display = ("reference", "artist", "amount_ghs", "status", "network", "number", "requested_at", "approved_by", "processed_at")
    list_filter = ("status", "network")
    search_fields = ("reference", "artist__stage_name", "number")

    def get_readonly_fields(self, request, obj=None):
        return [f.name for f in Payout._meta.fields]

    def has_add_permission(self, request):
        return False
