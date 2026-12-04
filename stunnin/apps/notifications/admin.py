from django.contrib import admin

from .models import SmsMessage


@admin.register(SmsMessage)
class SmsMessageAdmin(admin.ModelAdmin):
    list_display = ("sent_at", "to", "purpose", "status", "short_message")
    list_filter = ("status", "purpose")
    search_fields = ("to", "message")
    readonly_fields = ("to", "message", "purpose", "status", "provider_response", "sent_at")

    @admin.display(description="Message")
    def short_message(self, obj):
        return obj.message[:70]

    def has_add_permission(self, request):
        return False
