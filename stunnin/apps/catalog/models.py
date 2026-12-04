from django.conf import settings
from django.db import models
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from apps.core.media import RandomPath, protected_storage
from apps.core.phone import format_phone
from apps.core.utils import unique_slug

LANGUAGE_CHOICES = [
    ("twi", "Twi"),
    ("fante", "Fante"),
    ("ga", "Ga"),
    ("ewe", "Ewe"),
    ("dagbani", "Dagbani"),
    ("hausa", "Hausa"),
    ("english", "English"),
    ("pidgin", "Pidgin"),
    ("other", "Other"),
]
LANGUAGE_LABELS = dict(LANGUAGE_CHOICES)

REGION_CHOICES = [
    (r, r)
    for r in [
        "Ahafo", "Ashanti", "Bono", "Bono East", "Central", "Eastern", "Greater Accra", "North East",
        "Northern", "Oti", "Savannah", "Upper East", "Upper West", "Volta", "Western", "Western North",
    ]
]

RIGHTS_STATEMENT = (
    "I own this recording or have written permission from everyone who does "
    "(beat, samples and featured artists)."
)


class ReviewStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    PENDING = "pending", "In review"
    APPROVED = "approved", "Live"
    REJECTED = "rejected", "Needs changes"


class ProcessingStatus(models.TextChoices):
    QUEUED = "queued", "Queued"
    PROCESSING = "processing", "Processing"
    READY = "ready", "Ready"
    FAILED = "failed", "Processing failed"


class Genre(models.Model):
    name = models.CharField(max_length=60, unique=True)
    slug = models.SlugField(unique=True)
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "name"]

    def __str__(self):
        return self.name


class ArtistQuerySet(models.QuerySet):
    def public(self):
        return self.filter(status=Artist.Status.APPROVED)


class Artist(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "In review"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Needs changes"
        SUSPENDED = "suspended", "Suspended"

    class Network(models.TextChoices):
        MTN = "MTN", "MTN Mobile Money"
        VOD = "VOD", "Telecel Cash"
        ATL = "ATL", "AirtelTigo Money"

    user = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="artist")
    stage_name = models.CharField(max_length=80)
    slug = models.SlugField(max_length=90, unique=True, blank=True)
    bio = models.TextField(blank=True)
    hometown = models.CharField(max_length=80, blank=True)
    region = models.CharField(max_length=30, choices=REGION_CHOICES, blank=True)
    photo = models.ImageField(upload_to=RandomPath("artists/photos"), blank=True)
    photo_thumb = models.ImageField(upload_to=RandomPath("artists/photos"), blank=True, editable=False)
    cover_image = models.ImageField(upload_to=RandomPath("artists/covers"), blank=True)
    genres = models.ManyToManyField(Genre, blank=True, related_name="artists")
    languages = models.CharField(max_length=200, blank=True, help_text="Comma-separated language codes")
    instagram = models.URLField(blank=True)
    tiktok = models.URLField(blank=True)
    youtube = models.URLField(blank=True)
    x = models.URLField("X (Twitter)", blank=True)

    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    review_note = models.TextField(blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    is_featured = models.BooleanField(default=False)
    is_verified = models.BooleanField(default=False)

    is_minor = models.BooleanField("Under 18", default=False)
    guardian_name = models.CharField(max_length=120, blank=True)
    guardian_phone = models.CharField(max_length=12, blank=True)
    guardian_consent_at = models.DateTimeField(null=True, blank=True)
    rights_confirmed_at = models.DateTimeField(null=True, blank=True)

    payout_network = models.CharField(max_length=3, choices=Network.choices, blank=True)
    payout_number = models.CharField(max_length=12, blank=True)
    payout_name = models.CharField(max_length=120, blank=True)
    paystack_recipient_code = models.CharField(max_length=60, blank=True)
    payout_details_changed_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = ArtistQuerySet.as_manager()

    class Meta:
        ordering = ["stage_name"]

    def __str__(self):
        return self.stage_name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = unique_slug(Artist, self.stage_name, exclude_pk=self.pk)
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("catalog:artist_detail", args=[self.slug])

    @property
    def is_public(self):
        return self.status == self.Status.APPROVED

    @property
    def language_list(self):
        return [c for c in (self.languages or "").split(",") if c]

    @property
    def language_labels(self):
        return [LANGUAGE_LABELS.get(c, c) for c in self.language_list]

    @property
    def contact_phone(self):
        """Phone for SMS to this artist (never shown publicly). Minors: the guardian."""
        if self.is_minor and self.guardian_phone:
            return self.guardian_phone
        return self.user.phone if self.user_id and self.user else None

    def payout_destination(self):
        """(network, number, name). Minors are always paid to the guardian's wallet."""
        if self.is_minor:
            return self.payout_network, self.guardian_phone, self.guardian_name
        return self.payout_network, self.payout_number, self.payout_name

    @property
    def has_payout_details(self):
        network, number, name = self.payout_destination()
        return bool(network and number and name)

    @property
    def payout_number_display(self):
        return format_phone(self.payout_destination()[1])

    @property
    def socials(self):
        return [(label, url) for label, url in [
            ("Instagram", self.instagram), ("TikTok", self.tiktok), ("YouTube", self.youtube), ("X", self.x),
        ] if url]


class TrackQuerySet(models.QuerySet):
    def public(self):
        today = timezone.localdate()
        return self.filter(
            status=ReviewStatus.APPROVED,
            processing_status=ProcessingStatus.READY,
            artist__status=Artist.Status.APPROVED,
        ).filter(Q(release_date__isnull=True) | Q(release_date__lte=today))


class Track(models.Model):
    artist = models.ForeignKey(Artist, on_delete=models.CASCADE, related_name="tracks")
    title = models.CharField(max_length=120)
    slug = models.SlugField(max_length=140, unique=True, blank=True)
    featuring = models.CharField(max_length=200, blank=True)
    genre = models.ForeignKey(Genre, null=True, blank=True, on_delete=models.SET_NULL, related_name="tracks")
    language = models.CharField(max_length=20, choices=LANGUAGE_CHOICES, blank=True)

    audio_original = models.FileField(upload_to=RandomPath("audio/original"), storage=protected_storage, blank=True)
    audio_low = models.FileField(upload_to=RandomPath("audio/low"), storage=protected_storage, blank=True, editable=False)
    audio_high = models.FileField(upload_to=RandomPath("audio/high"), storage=protected_storage, blank=True, editable=False)
    duration_seconds = models.PositiveIntegerField(default=0)
    cover_image = models.ImageField(upload_to=RandomPath("covers"), blank=True)
    cover_thumb = models.ImageField(upload_to=RandomPath("covers"), blank=True, editable=False)
    release_date = models.DateField(null=True, blank=True)
    exclusive_until = models.DateField(null=True, blank=True, help_text="Stunnin early-release window ends on this date")
    is_explicit = models.BooleanField(default=False)
    lyrics = models.TextField(blank=True)

    status = models.CharField(max_length=10, choices=ReviewStatus.choices, default=ReviewStatus.DRAFT, db_index=True)
    review_note = models.TextField(blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    processing_status = models.CharField(max_length=10, choices=ProcessingStatus.choices, default=ProcessingStatus.QUEUED, db_index=True)
    processing_error = models.TextField(blank=True)

    play_count = models.PositiveIntegerField(default=0)
    like_count = models.PositiveIntegerField(default=0)
    rights_confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = TrackQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.title} by {self.artist}"

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = unique_slug(Track, f"{self.artist.stage_name} {self.title}", max_length=130, exclude_pk=self.pk)
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("catalog:track_detail", args=[self.slug])

    @property
    def is_public(self):
        today = timezone.localdate()
        return (
            self.status == ReviewStatus.APPROVED
            and self.processing_status == ProcessingStatus.READY
            and self.artist.status == Artist.Status.APPROVED
            and (self.release_date is None or self.release_date <= today)
        )

    @property
    def is_exclusive(self):
        return bool(self.exclusive_until and self.exclusive_until >= timezone.localdate())

    def can_stream(self, user):
        if self.is_public:
            return True
        if user is not None and user.is_authenticated:
            return user.is_staff or (self.artist.user_id == user.pk)
        return False

    def status_chip(self):
        """(label, css modifier) for studio lists."""
        if self.processing_status == ProcessingStatus.FAILED:
            return "Processing failed", "error"
        if self.status == ReviewStatus.APPROVED and self.processing_status == ProcessingStatus.READY:
            return "Live", "ok"
        if self.processing_status in (ProcessingStatus.QUEUED, ProcessingStatus.PROCESSING) and self.status != ReviewStatus.REJECTED:
            if self.status == ReviewStatus.PENDING:
                return "In review", "info"
            return "Processing", "info"
        return {
            ReviewStatus.DRAFT: ("Draft", "muted"),
            ReviewStatus.PENDING: ("In review", "info"),
            ReviewStatus.REJECTED: ("Needs changes", "warn"),
            ReviewStatus.APPROVED: ("Live", "ok"),
        }[self.status]

    @property
    def cover_url(self):
        if self.cover_thumb:
            return self.cover_thumb.url
        if self.cover_image:
            return self.cover_image.url
        if self.artist.photo_thumb:
            return self.artist.photo_thumb.url
        return ""

    @property
    def stream_file_low(self):
        return self.audio_low or self.audio_high or self.audio_original

    @property
    def stream_file_high(self):
        return self.audio_high or self.audio_low or self.audio_original


class VideoQuerySet(models.QuerySet):
    def public(self):
        return self.filter(status=ReviewStatus.APPROVED, processing_status=ProcessingStatus.READY).filter(
            Q(artist__isnull=True) | Q(artist__status=Artist.Status.APPROVED)
        )


class Video(models.Model):
    class Kind(models.TextChoices):
        MUSIC_VIDEO = "music_video", "Music video"
        EVENT_RECAP = "event_recap", "Event recap"
        FULL_SET = "full_set", "Full set"
        BEHIND_THE_SCENES = "behind_the_scenes", "Behind the scenes"
        SHORT = "short", "Short"

    class Source(models.TextChoices):
        UPLOAD = "upload", "Uploaded file"
        YOUTUBE = "youtube", "YouTube"

    artist = models.ForeignKey(Artist, null=True, blank=True, on_delete=models.CASCADE, related_name="videos")
    event = models.ForeignKey("events.Event", null=True, blank=True, on_delete=models.SET_NULL, related_name="videos")
    title = models.CharField(max_length=140)
    slug = models.SlugField(max_length=150, unique=True, blank=True)
    description = models.TextField(blank=True)
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.MUSIC_VIDEO)
    source = models.CharField(max_length=10, choices=Source.choices, default=Source.YOUTUBE)
    video_file = models.FileField(upload_to=RandomPath("video"), storage=protected_storage, blank=True)
    youtube_id = models.CharField(max_length=20, blank=True)
    thumbnail = models.ImageField(upload_to=RandomPath("thumbnails"), blank=True)
    duration_seconds = models.PositiveIntegerField(default=0)

    status = models.CharField(max_length=10, choices=ReviewStatus.choices, default=ReviewStatus.DRAFT, db_index=True)
    review_note = models.TextField(blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    processing_status = models.CharField(max_length=10, choices=ProcessingStatus.choices, default=ProcessingStatus.QUEUED)
    processing_error = models.TextField(blank=True)
    view_count = models.PositiveIntegerField(default=0)
    rights_confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = VideoQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = unique_slug(Video, self.title, max_length=140, exclude_pk=self.pk)
        if self.source == self.Source.YOUTUBE and self.processing_status == ProcessingStatus.QUEUED:
            self.processing_status = ProcessingStatus.READY
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("catalog:video_detail", args=[self.slug])

    @property
    def is_public(self):
        artist_ok = self.artist_id is None or self.artist.status == Artist.Status.APPROVED
        return self.status == ReviewStatus.APPROVED and self.processing_status == ProcessingStatus.READY and artist_ok

    def can_stream(self, user):
        if self.is_public:
            return True
        if user is not None and user.is_authenticated:
            return user.is_staff or (self.artist_id and self.artist.user_id == user.pk)
        return False

    @property
    def thumbnail_url(self):
        if self.thumbnail:
            return self.thumbnail.url
        if self.youtube_id:
            return f"https://i.ytimg.com/vi/{self.youtube_id}/hqdefault.jpg"
        return ""

    status_chip = Track.status_chip


class Playlist(models.Model):
    title = models.CharField(max_length=120)
    slug = models.SlugField(max_length=130, unique=True, blank=True)
    description = models.TextField(blank=True)
    cover_image = models.ImageField(upload_to=RandomPath("playlists"), blank=True)
    cover_thumb = models.ImageField(upload_to=RandomPath("playlists"), blank=True, editable=False)
    is_featured = models.BooleanField(default=False)
    sort_order = models.PositiveSmallIntegerField(default=0)
    curated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    tracks = models.ManyToManyField(Track, through="PlaylistTrack", related_name="playlists")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sort_order", "title"]

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = unique_slug(Playlist, self.title, exclude_pk=self.pk)
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse("catalog:playlist_detail", args=[self.slug])

    def public_tracks(self):
        ids = Track.objects.public().values("pk")
        return [pt.track for pt in self.items.filter(track__in=ids).select_related("track__artist").order_by("position")]

    @property
    def cover_url(self):
        if self.cover_thumb:
            return self.cover_thumb.url
        return self.cover_image.url if self.cover_image else ""


class PlaylistTrack(models.Model):
    playlist = models.ForeignKey(Playlist, on_delete=models.CASCADE, related_name="items")
    track = models.ForeignKey(Track, on_delete=models.CASCADE, related_name="+")
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["position"]
        constraints = [models.UniqueConstraint(fields=["playlist", "track"], name="unique_playlist_track")]


class Follow(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="follows")
    artist = models.ForeignKey(Artist, on_delete=models.CASCADE, related_name="followers")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "artist"], name="unique_follow")]


class TrackLike(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="likes")
    track = models.ForeignKey(Track, on_delete=models.CASCADE, related_name="likes")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "track"], name="unique_track_like")]


class PlayEvent(models.Model):
    track = models.ForeignKey(Track, on_delete=models.CASCADE, related_name="plays")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    session_key = models.CharField(max_length=64, blank=True, db_index=True)
    listened_seconds = models.PositiveIntegerField(default=0)
    quality = models.CharField(max_length=4, choices=[("low", "Low"), ("high", "High")], default="low")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        indexes = [models.Index(fields=["track", "created_at"])]


class BookingRequest(models.Model):
    class Status(models.TextChoices):
        NEW = "new", "New"
        CONTACTED = "contacted", "Contacted"
        CLOSED = "closed", "Closed"

    artist = models.ForeignKey(Artist, on_delete=models.CASCADE, related_name="bookings")
    requester_name = models.CharField("Your name", max_length=120)
    phone = models.CharField("Phone number", max_length=12)
    email = models.EmailField(blank=True)
    event_date = models.DateField()
    location = models.CharField(max_length=160)
    event_type = models.CharField(max_length=80, help_text="Wedding, church programme, campus show...")
    budget_ghs = models.DecimalField("Budget (GHS)", max_digits=10, decimal_places=2, null=True, blank=True)
    message = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.NEW)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.requester_name} for {self.artist} on {self.event_date}"


class ContentReport(models.Model):
    class Kind(models.TextChoices):
        TRACK = "track", "Track"
        VIDEO = "video", "Video"
        ARTIST = "artist", "Artist"

    class Reason(models.TextChoices):
        COPYRIGHT = "copyright", "It uses my work without permission (copyright)"
        OFFENSIVE = "offensive", "It's offensive or harmful"
        OTHER = "other", "Something else"

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        ACTIONED = "actioned", "Content hidden"
        DISMISSED = "dismissed", "Dismissed"

    content_kind = models.CharField(max_length=10, choices=Kind.choices)
    object_id = models.PositiveIntegerField()
    reason = models.CharField(max_length=12, choices=Reason.choices)
    details = models.TextField(blank=True)
    reporter = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    reporter_contact = models.CharField(max_length=120, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    handled_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    handled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    MODEL_MAP = {"track": Track, "video": Video, "artist": Artist}

    def get_object(self):
        return self.MODEL_MAP[self.content_kind].objects.filter(pk=self.object_id).first()
