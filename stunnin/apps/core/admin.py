from django.contrib import admin
from django.shortcuts import redirect

from .models import SiteConfig


@admin.register(SiteConfig)
class SiteConfigAdmin(admin.ModelAdmin):
    """Single row. The friendlier editor lives at /team/settings/."""

    readonly_fields = ("updated_at", "updated_by")

    def has_add_permission(self, request):
        return not SiteConfig.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        obj = SiteConfig.load()
        return redirect("admin:core_siteconfig_change", obj.pk)
