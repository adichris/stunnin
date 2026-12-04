from django import forms
from django.contrib import admin

from apps.core.media import ImageSpecFormMixin

from .models import Event, Ticket, TicketOrder, TicketOrderItem, TicketType


class EventAdminForm(ImageSpecFormMixin, forms.ModelForm):
    image_specs = {"poster": [("poster", "width", 1600)]}

    class Meta:
        model = Event
        fields = "__all__"


class TicketTypeInline(admin.TabularInline):
    model = TicketType
    extra = 1
    fields = ("name", "description", "price_ghs", "quantity", "max_per_order", "sales_start", "sales_end", "sort_order")


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    form = EventAdminForm
    list_display = ("title", "starts_at", "city", "venue_name", "status", "is_featured")
    list_filter = ("status", "is_featured", "city")
    search_fields = ("title", "venue_name", "city")
    filter_horizontal = ("lineup",)
    inlines = [TicketTypeInline]
    date_hierarchy = "starts_at"
    readonly_fields = ("created_by",)

    def save_model(self, request, obj, form, change):
        if not obj.created_by_id:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


class TicketOrderItemInline(admin.TabularInline):
    model = TicketOrderItem
    extra = 0
    readonly_fields = ("ticket_type", "quantity", "unit_price_ghs")
    can_delete = False


class TicketInline(admin.TabularInline):
    model = Ticket
    extra = 0
    readonly_fields = ("code", "ticket_type", "checked_in_at", "checked_in_by")
    can_delete = False


@admin.register(TicketOrder)
class TicketOrderAdmin(admin.ModelAdmin):
    list_display = ("reference", "event", "buyer_name", "buyer_phone", "total_ghs", "status", "created_at", "paid_at")
    list_filter = ("status", "event")
    search_fields = ("reference", "buyer_name", "buyer_phone", "buyer_email")
    readonly_fields = ("reference", "access_token", "payment", "total_ghs", "paid_at", "created_at")
    inlines = [TicketOrderItemInline, TicketInline]
    raw_id_fields = ("user",)


@admin.register(Ticket)
class TicketAdmin(admin.ModelAdmin):
    list_display = ("code", "ticket_type", "order", "checked_in_at", "checked_in_by")
    list_filter = ("ticket_type__event",)
    search_fields = ("code", "order__reference", "order__buyer_phone")
    readonly_fields = ("code", "order", "ticket_type", "checked_in_at", "checked_in_by")
