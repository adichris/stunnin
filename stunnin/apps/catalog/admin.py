from django import forms
from django.contrib import admin
from django.utils import timezone

from apps.core.media import ImageSpecFormMixin

from .models import (Artist, BookingRequest, ContentReport, Follow, Genre, PlayEvent, Playlist, PlaylistTrack, Track,
                     TrackLike, Video)


class ArtistAdminForm(ImageSpecFormMixin, forms.ModelForm):
    image_specs = {"photo": [("photo", "square", 800), ("photo_thumb", "square", 300)], "cover_image": [("cover_image", "width", 1600)]}

    class Meta:
        model = Artist
        fields = "__all__"


class TrackAdminForm(ImageSpecFormMixin, forms.ModelForm):
    image_specs = {"cover_image": [("cover_image", "square", 1000), ("cover_thumb", "square", 300)]}

    class Meta:
        model = Track
        fields = "__all__"


class VideoAdminForm(ImageSpecFormMixin, forms.ModelForm):
    image_specs = {"thumbnail": [("thumbnail", "width", 1280)]}

    class Meta:
        model = Video
        fields = "__all__"


class PlaylistAdminForm(ImageSpecFormMixin, forms.ModelForm):
    image_specs = {"cover_image": [("cover_image", "square", 1000), ("cover_thumb", "square", 300)]}

    class Meta:
        model = Playlist
        fields = "__all__"


@admin.action(description="Approve selected (no SMS; use the team review queue for that)")
def approve_selected(modeladmin, request, queryset):
    n = queryset.update(status="approved", approved_by=request.user, approved_at=timezone.now())
    modeladmin.message_user(request, f"Approved {n}.")


@admin.register(Genre)
class GenreAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "sort_order")
    list_editable = ("sort_order",)
    prepopulated_fields = {"slug": ("name",)}


@admin.register(Artist)
class ArtistAdmin(admin.ModelAdmin):
    form = ArtistAdminForm
    list_display = ("stage_name", "status", "region", "is_minor", "is_featured", "is_verified", "approved_by", "approved_at")
    list_filter = ("status", "is_featured", "is_verified", "is_minor", "region", "genres")
    search_fields = ("stage_name", "hometown", "user__phone", "user__email")
    readonly_fields = ("approved_by", "approved_at", "rights_confirmed_at", "guardian_consent_at", "paystack_recipient_code",
                       "payout_details_changed_at", "created_at", "updated_at")
    filter_horizontal = ("genres",)
    raw_id_fields = ("user",)
    actions = [approve_selected]
    fieldsets = (
        (None, {"fields": ("user", "stage_name", "slug", "bio", "hometown", "region", "genres", "languages", "photo", "cover_image")}),
        ("Social", {"fields": ("instagram", "tiktok", "youtube", "x")}),
        ("Review", {"fields": ("status", "review_note", "approved_by", "approved_at", "is_featured", "is_verified", "rights_confirmed_at")}),
        ("Under 18", {"fields": ("is_minor", "guardian_name", "guardian_phone", "guardian_consent_at")}),
        ("Payouts", {"fields": ("payout_network", "payout_number", "payout_name", "paystack_recipient_code", "payout_details_changed_at")}),
        ("Dates", {"fields": ("created_at", "updated_at")}),
    )


@admin.register(Track)
class TrackAdmin(admin.ModelAdmin):
    form = TrackAdminForm
    list_display = ("title", "artist", "status", "processing_status", "play_count", "like_count", "release_date", "created_at")
    list_filter = ("status", "processing_status", "genre", "language", "is_explicit")
    search_fields = ("title", "artist__stage_name", "featuring")
    readonly_fields = ("duration_seconds", "play_count", "like_count", "approved_by", "approved_at", "rights_confirmed_at", "processing_error")
    raw_id_fields = ("artist",)
    actions = [approve_selected]


@admin.register(Video)
class VideoAdmin(admin.ModelAdmin):
    form = VideoAdminForm
    list_display = ("title", "kind", "source", "artist", "event", "status", "processing_status", "view_count")
    list_filter = ("kind", "source", "status", "processing_status")
    search_fields = ("title", "artist__stage_name", "event__title")
    readonly_fields = ("duration_seconds", "view_count", "approved_by", "approved_at", "processing_error")
    raw_id_fields = ("artist", "event")
    actions = [approve_selected]


class PlaylistTrackInline(admin.TabularInline):
    model = PlaylistTrack
    raw_id_fields = ("track",)
    extra = 3


@admin.register(Playlist)
class PlaylistAdmin(admin.ModelAdmin):
    form = PlaylistAdminForm
    list_display = ("title", "is_featured", "sort_order", "curated_by")
    list_editable = ("is_featured", "sort_order")
    inlines = [PlaylistTrackInline]
    readonly_fields = ("curated_by",)

    def save_model(self, request, obj, form, change):
        if not obj.curated_by_id:
            obj.curated_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(BookingRequest)
class BookingRequestAdmin(admin.ModelAdmin):
    list_display = ("artist", "requester_name", "event_date", "location", "event_type", "status", "created_at")
    list_filter = ("status",)
    search_fields = ("artist__stage_name", "requester_name", "phone", "location")


@admin.register(ContentReport)
class ContentReportAdmin(admin.ModelAdmin):
    list_display = ("content_kind", "object_id", "reason", "status", "created_at", "handled_by")
    list_filter = ("status", "reason", "content_kind")


@admin.register(PlayEvent)
class PlayEventAdmin(admin.ModelAdmin):
    list_display = ("track", "user", "listened_seconds", "quality", "created_at")
    list_filter = ("quality",)
    raw_id_fields = ("track", "user")


@admin.register(Follow)
class FollowAdmin(admin.ModelAdmin):
    list_display = ("user", "artist", "created_at")
    raw_id_fields = ("user", "artist")


@admin.register(TrackLike)
class TrackLikeAdmin(admin.ModelAdmin):
    list_display = ("user", "track", "created_at")
    raw_id_fields = ("user", "track")
