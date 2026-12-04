"""Site-wide settings the Stunnin team edits from the team dashboard (/team/settings/).

Secrets and server infrastructure (secret key, database, Paystack/Arkesel API keys, media paths, hosts)
stay in the environment on purpose: a leaked staff login must not be able to read or swap payment keys.
"""

from decimal import Decimal

from django.conf import settings
from django.core.cache import cache
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

CACHE_KEY = "stunnin:site-config"
CACHE_SECONDS = 60


def _default(name, fallback):
    return getattr(settings, name, fallback)


class SiteConfig(models.Model):
    # Brand and contact
    tagline = models.CharField(max_length=120, default="...harnessing talents")
    contact_email = models.EmailField(blank=True)
    contact_phone = models.CharField(max_length=20, blank=True, help_text="Shown on legal pages and error messages")
    whatsapp_number = models.CharField(max_length=20, blank=True)
    announcement = models.CharField(max_length=200, blank=True, help_text="Optional banner shown at the top of every page")

    # Access
    signups_open = models.BooleanField(default=True, help_text="Fans can create accounts")
    artist_applications_open = models.BooleanField(default=True, help_text="Artists can apply through Join as an artist")

    # Money
    tip_artist_share_percent = models.DecimalField(
        max_digits=5, decimal_places=2, validators=[MinValueValidator(0), MaxValueValidator(100)],
        help_text="Share of each tip credited to the artist",
    )
    default_contestant_share_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("20"), validators=[MinValueValidator(0), MaxValueValidator(100)],
        help_text="Default vote share for new talent hunts",
    )
    payout_minimum_ghs = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(1)])
    ticket_reservation_minutes = models.PositiveSmallIntegerField(validators=[MinValueValidator(5), MaxValueValidator(120)])
    payment_fallback_email_domain = models.CharField(
        max_length=120, help_text="Paystack needs an email. Buyers without one get <phone>@this-domain",
    )

    # SMS
    sms_enabled = models.BooleanField(default=True, help_text="Off: messages are only logged, not sent")
    sms_sender_id = models.CharField(max_length=11, help_text="Must be registered in the Arkesel dashboard first")
    sms_rate_limit_per_hour = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(100)])

    # Media
    max_audio_upload_mb = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(200)])
    max_video_upload_mb = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(2000)])
    max_image_upload_mb = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(20)])
    stream_link_hours = models.PositiveSmallIntegerField(
        default=6, validators=[MinValueValidator(1), MaxValueValidator(48)], help_text="How long signed audio/video links work",
    )

    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        verbose_name = "site settings"
        verbose_name_plural = "site settings"

    def __str__(self):
        return "Site settings"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)
        cache.delete(CACHE_KEY)

    def delete(self, *args, **kwargs):
        raise ValueError("Site settings can't be deleted.")

    @classmethod
    def env_defaults(cls):
        """First-run values come from the environment so existing .env files keep working."""
        return {
            "tip_artist_share_percent": _default("TIP_ARTIST_SHARE_PERCENT", Decimal("85")),
            "payout_minimum_ghs": _default("PAYOUT_MINIMUM_GHS", Decimal("20")),
            "ticket_reservation_minutes": _default("TICKET_RESERVATION_MINUTES", 20),
            "payment_fallback_email_domain": _default("PAYSTACK_FALLBACK_EMAIL_DOMAIN", "pay.stunnin.example.com"),
            "sms_sender_id": _default("ARKESEL_SENDER_ID", "STUNNIN"),
            "sms_rate_limit_per_hour": _default("SMS_RATE_LIMIT_PER_HOUR", 8),
            "max_audio_upload_mb": _default("MAX_AUDIO_UPLOAD_MB", 50),
            "max_video_upload_mb": _default("MAX_VIDEO_UPLOAD_MB", 500),
            "max_image_upload_mb": _default("MAX_IMAGE_UPLOAD_MB", 5),
            "stream_link_hours": max(1, _default("MEDIA_URL_MAX_AGE", 6 * 3600) // 3600),
        }

    @classmethod
    def load(cls):
        obj = cache.get(CACHE_KEY)
        if obj is None:
            obj, _ = cls.objects.get_or_create(pk=1, defaults=cls.env_defaults())
            cache.set(CACHE_KEY, obj, CACHE_SECONDS)
        return obj


def config():
    """The current SiteConfig (cached for a minute, refreshed immediately when saved)."""
    return SiteConfig.load()
