import re

from django import forms
from django.utils import timezone

from apps.catalog.models import LANGUAGE_CHOICES, RIGHTS_STATEMENT, Artist, BookingRequest, Genre, Track, Video
from apps.core.media import ImageSpecFormMixin, validate_audio_upload, validate_video_upload
from apps.core.phone import GhanaPhoneField

YOUTUBE_RE = re.compile(r"(?:youtu\.be/|youtube(?:-nocookie)?\.com/(?:watch\?(?:.*&)?v=|embed/|shorts/|live/|v/))([A-Za-z0-9_-]{11})")


def parse_youtube_id(value):
    value = (value or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", value):
        return value
    match = YOUTUBE_RE.search(value)
    return match.group(1) if match else None


class RightsField(forms.BooleanField):
    def __init__(self, **kwargs):
        kwargs.setdefault("label", RIGHTS_STATEMENT)
        kwargs.setdefault("error_messages", {"required": "Tick the rights statement to continue."})
        super().__init__(**kwargs)


class ArtistProfileForm(ImageSpecFormMixin, forms.ModelForm):
    image_specs = {
        "photo": [("photo", "square", 800), ("photo_thumb", "square", 300)],
        "cover_image": [("cover_image", "width", 1600)],
    }

    phone = GhanaPhoneField(help_text="We text you here when your music is approved or someone books you. Never shown publicly.")
    genres = forms.ModelMultipleChoiceField(queryset=Genre.objects.all(), widget=forms.CheckboxSelectMultiple, required=False)
    language_codes = forms.MultipleChoiceField(
        label="Languages you perform in", choices=LANGUAGE_CHOICES, widget=forms.CheckboxSelectMultiple, required=False
    )
    guardian_phone_input = GhanaPhoneField(label="Parent or guardian's phone", required=False,
                                           help_text="Payouts for under-18 artists go to this Mobile Money number.")
    guardian_consent = forms.BooleanField(
        label="My parent or guardian has read the artist agreement and agrees to me joining Stunnin.", required=False
    )
    rights = RightsField()

    class Meta:
        model = Artist
        fields = [
            "stage_name", "bio", "hometown", "region", "genres", "photo", "cover_image",
            "instagram", "tiktok", "youtube", "x", "is_minor", "guardian_name",
        ]
        widgets = {"bio": forms.Textarea(attrs={"rows": 5})}
        labels = {
            "bio": "About you",
            "photo": "Profile photo (square works best)",
            "cover_image": "Cover image (wide, optional)",
            "is_minor": "I'm under 18",
            "guardian_name": "Parent or guardian's full name",
        }

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        if user is not None:
            self.fields["phone"].initial = user.phone
        if self.instance.pk:
            self.fields["language_codes"].initial = self.instance.language_list
            self.fields["guardian_phone_input"].initial = self.instance.guardian_phone
            self.fields["guardian_consent"].initial = bool(self.instance.guardian_consent_at)
            self.fields["rights"].initial = bool(self.instance.rights_confirmed_at)

    def clean_phone(self):
        from apps.accounts.models import User

        phone = self.cleaned_data["phone"]
        if self.user and User.objects.filter(phone=phone).exclude(pk=self.user.pk).exists():
            raise forms.ValidationError("Another account already uses this number.")
        return phone

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("is_minor"):
            if not cleaned.get("guardian_name"):
                self.add_error("guardian_name", "Add your parent or guardian's name.")
            if not cleaned.get("guardian_phone_input"):
                self.add_error("guardian_phone_input", "Add your parent or guardian's phone number.")
            if not cleaned.get("guardian_consent"):
                self.add_error("guardian_consent", "Your parent or guardian has to agree before you can join.")
        if not cleaned.get("photo") and not self.instance.photo:
            self.add_error("photo", "Add a photo so fans can recognise you.")
        return cleaned

    def save(self, commit=True):
        artist = super().save(commit=False)
        now = timezone.now()
        artist.languages = ",".join(self.cleaned_data.get("language_codes") or [])
        if artist.is_minor:
            artist.guardian_phone = self.cleaned_data.get("guardian_phone_input") or ""
            if not artist.guardian_consent_at:
                artist.guardian_consent_at = now
        else:
            artist.guardian_name = ""
            artist.guardian_phone = ""
            artist.guardian_consent_at = None
        artist.rights_confirmed_at = now
        if self.user is not None:
            artist.user = self.user
            if self.user.phone != self.cleaned_data["phone"]:
                self.user.phone = self.cleaned_data["phone"]
                self.user.save(update_fields=["phone"])
        if commit:
            artist.save()
            self.save_m2m()
        return artist


class PayoutDetailsForm(forms.Form):
    payout_network = forms.ChoiceField(label="Mobile Money network", choices=Artist.Network.choices)
    payout_number = GhanaPhoneField(label="Mobile Money number", required=False)
    payout_name = forms.CharField(label="Name on the wallet", max_length=120, required=False)
    password = forms.CharField(label="Your Stunnin password", widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
                               help_text="We ask for this because payout details control where your money goes.")

    def __init__(self, *args, artist, user, **kwargs):
        self.artist = artist
        self.user = user
        super().__init__(*args, **kwargs)
        self.fields["payout_network"].initial = artist.payout_network
        self.fields["payout_number"].initial = artist.payout_number
        self.fields["payout_name"].initial = artist.payout_name
        if artist.is_minor:
            del self.fields["payout_number"]
            del self.fields["payout_name"]

    def clean_password(self):
        password = self.cleaned_data["password"]
        if not self.user.check_password(password):
            raise forms.ValidationError("That password isn't right.")
        return password

    def clean(self):
        cleaned = super().clean()
        if not self.artist.is_minor:
            if not cleaned.get("payout_number"):
                self.add_error("payout_number", "Add the Mobile Money number to pay.")
            if not cleaned.get("payout_name"):
                self.add_error("payout_name", "Add the name registered on the wallet.")
        return cleaned


class TrackForm(ImageSpecFormMixin, forms.ModelForm):
    image_specs = {"cover_image": [("cover_image", "square", 1000), ("cover_thumb", "square", 300)]}
    rights = RightsField()

    class Meta:
        model = Track
        fields = [
            "title", "featuring", "genre", "language", "audio_original", "cover_image",
            "release_date", "exclusive_until", "is_explicit", "lyrics",
        ]
        widgets = {
            "release_date": forms.DateInput(attrs={"type": "date"}),
            "exclusive_until": forms.DateInput(attrs={"type": "date"}),
            "lyrics": forms.Textarea(attrs={"rows": 6}),
        }
        labels = {
            "featuring": "Featuring (optional)",
            "audio_original": "Song file (MP3, WAV, M4A or FLAC)",
            "cover_image": "Cover art (square, at least 1000 x 1000)",
            "release_date": "Release date (optional)",
            "exclusive_until": "Stunnin exclusive until (optional)",
            "is_explicit": "Explicit lyrics",
            "lyrics": "Lyrics (optional)",
        }
        help_texts = {"exclusive_until": "Fans hear it here first. Leave empty if it's out everywhere."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["audio_original"].required = not self.instance.pk
        self.fields["audio_original"].widget.attrs["accept"] = "audio/*,.mp3,.wav,.m4a,.aac,.flac"
        self.fields["cover_image"].widget.attrs["accept"] = "image/jpeg,image/png,image/webp"

    def clean_audio_original(self):
        upload = self.cleaned_data.get("audio_original")
        if upload and "audio_original" in self.changed_data:
            validate_audio_upload(upload)
        return upload


class VideoForm(ImageSpecFormMixin, forms.ModelForm):
    image_specs = {"thumbnail": [("thumbnail", "width", 1280)]}
    youtube_url = forms.CharField(label="YouTube link", required=False,
                                  help_text="Paste the link from the Share button, like https://youtu.be/abc123XYZ00")
    rights = RightsField()

    class Meta:
        model = Video
        fields = ["title", "description", "kind", "source", "video_file", "thumbnail"]
        widgets = {"source": forms.RadioSelect, "description": forms.Textarea(attrs={"rows": 3})}
        labels = {"video_file": "Video file (MP4 or MOV)", "thumbnail": "Thumbnail (optional)", "description": "Description (optional)"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["kind"].choices = [
            (Video.Kind.MUSIC_VIDEO, "Music video"), (Video.Kind.BEHIND_THE_SCENES, "Behind the scenes"), (Video.Kind.SHORT, "Short"),
        ]
        self.fields["video_file"].widget.attrs["accept"] = "video/mp4,video/quicktime,.mp4,.mov"
        if self.instance.youtube_id:
            self.fields["youtube_url"].initial = f"https://youtu.be/{self.instance.youtube_id}"

    def clean(self):
        cleaned = super().clean()
        source = cleaned.get("source")
        if source == Video.Source.YOUTUBE:
            youtube_id = parse_youtube_id(cleaned.get("youtube_url"))
            if not youtube_id:
                self.add_error("youtube_url", "That doesn't look like a YouTube link. Copy it from the Share button and paste it here.")
            cleaned["youtube_id"] = youtube_id
        elif source == Video.Source.UPLOAD:
            upload = cleaned.get("video_file")
            if not upload and not self.instance.video_file:
                self.add_error("video_file", "Choose a video file to upload.")
            elif upload and "video_file" in self.changed_data:
                try:
                    validate_video_upload(upload)
                except forms.ValidationError as exc:
                    self.add_error("video_file", exc)
        return cleaned

    def save(self, commit=True):
        video = super().save(commit=False)
        if video.source == Video.Source.YOUTUBE:
            video.youtube_id = self.cleaned_data.get("youtube_id") or ""
            video.processing_status = "ready"
        elif "video_file" in self.changed_data:
            video.processing_status = "queued"
        video.rights_confirmed_at = timezone.now()
        if commit:
            video.save()
        return video


class PayoutRequestForm(forms.Form):
    amount = forms.DecimalField(label="Amount (GHS)", min_value=0, max_digits=10, decimal_places=2,
                                widget=forms.NumberInput(attrs={"step": "0.01", "inputmode": "decimal"}))


class BookingStatusForm(forms.Form):
    status = forms.ChoiceField(choices=BookingRequest.Status.choices)


class ReviewForm(forms.Form):
    decision = forms.ChoiceField(choices=[("approve", "Approve"), ("changes", "Needs changes")])
    note = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}))

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("decision") == "changes" and not cleaned.get("note"):
            self.add_error("note", "Tell the artist what to change.")
        return cleaned


class SiteConfigForm(forms.ModelForm):
    """Team dashboard settings. Secrets (API keys) are deliberately not here: they live in .env."""

    SECTIONS = [
        ("Brand and contact", ["tagline", "contact_email", "contact_phone", "whatsapp_number", "announcement"]),
        ("Access", ["signups_open", "artist_applications_open"]),
        ("Money", ["tip_artist_share_percent", "default_contestant_share_percent", "payout_minimum_ghs",
                   "ticket_reservation_minutes", "payment_fallback_email_domain"]),
        ("SMS", ["sms_enabled", "sms_sender_id", "sms_rate_limit_per_hour"]),
        ("Uploads and streaming", ["max_audio_upload_mb", "max_video_upload_mb", "max_image_upload_mb", "stream_link_hours"]),
    ]

    class Meta:
        from apps.core.models import SiteConfig

        model = SiteConfig
        exclude = ["updated_by"]
        labels = {
            "tip_artist_share_percent": "Artist share of tips (%)",
            "default_contestant_share_percent": "Default contestant share of votes (%)",
            "payout_minimum_ghs": "Minimum payout (GHS)",
            "ticket_reservation_minutes": "Ticket hold time while paying (minutes)",
            "sms_enabled": "Send SMS through Arkesel",
            "sms_sender_id": "SMS sender ID",
            "sms_rate_limit_per_hour": "Max SMS per phone number per hour",
            "max_audio_upload_mb": "Max audio upload (MB)",
            "max_video_upload_mb": "Max video upload (MB)",
            "max_image_upload_mb": "Max image upload (MB)",
            "stream_link_hours": "Stream link lifetime (hours)",
        }

    def clean_sms_sender_id(self):
        value = self.cleaned_data["sms_sender_id"].strip()
        if not re.fullmatch(r"[A-Za-z0-9 ]{3,11}", value):
            raise forms.ValidationError("Use 3 to 11 letters or numbers, like STUNNIN.")
        return value

    def sections(self):
        return [(title, [self[name] for name in names]) for title, names in self.SECTIONS]
