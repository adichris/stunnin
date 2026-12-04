import secrets
from datetime import timedelta

from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.models import AbstractUser, UserManager
from django.db import models
from django.utils import timezone

from apps.core.phone import format_phone, try_normalize


class StunninUserManager(UserManager):
    def create_user(self, username=None, email=None, password=None, **extra):
        username = username or self.model.generate_username()
        return super().create_user(username, email or None, password, **extra)

    def create_superuser(self, username=None, email=None, password=None, **extra):
        username = username or self.model.generate_username()
        return super().create_superuser(username, email or None, password, **extra)


class User(AbstractUser):
    phone = models.CharField(max_length=12, unique=True, null=True, blank=True, help_text="Stored as 233XXXXXXXXX")
    email = models.EmailField("email address", unique=True, null=True, blank=True)
    display_name = models.CharField(max_length=80, blank=True)
    low_data_mode = models.BooleanField("Lite mode", default=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    REQUIRED_FIELDS = ["phone"]
    objects = StunninUserManager()

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return self.display_name or self.username

    @staticmethod
    def generate_username():
        return "u" + secrets.token_hex(6)

    @property
    def name(self):
        return self.display_name or self.get_full_name() or format_phone(self.phone) or self.username

    @property
    def phone_display(self):
        return format_phone(self.phone)

    def save(self, *args, **kwargs):
        if self.email:
            self.email = self.email.strip().lower()
        else:
            self.email = None
        if self.phone:
            self.phone = try_normalize(self.phone) or self.phone
        else:
            self.phone = None
        if not self.username:
            self.username = self.generate_username()
        super().save(*args, **kwargs)

    def anonymise(self):
        """Delete personal data but keep the row so payments, orders and ledgers stay intact."""
        self.username = f"deleted-{self.pk}-{secrets.token_hex(3)}"
        self.phone = None
        self.email = None
        self.display_name = "Deleted user"
        self.first_name = ""
        self.last_name = ""
        self.is_active = False
        self.is_staff = False
        self.deleted_at = timezone.now()
        self.set_unusable_password()
        self.save()


class PasswordResetCode(models.Model):
    MAX_ATTEMPTS = 5
    LIFETIME = timedelta(minutes=10)

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="reset_codes")
    code_hash = models.CharField(max_length=128)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    @classmethod
    def issue(cls, user):
        """Invalidate older codes and return (instance, raw_code)."""
        cls.objects.filter(user=user, used_at__isnull=True).update(used_at=timezone.now())
        code = f"{secrets.randbelow(1_000_000):06d}"
        obj = cls.objects.create(user=user, code_hash=make_password(code), expires_at=timezone.now() + cls.LIFETIME)
        return obj, code

    @property
    def is_usable(self):
        return self.used_at is None and self.attempts < self.MAX_ATTEMPTS and timezone.now() < self.expires_at

    def verify(self, code):
        """Count the attempt and return True when the code matches."""
        if not self.is_usable:
            return False
        self.attempts += 1
        ok = check_password((code or "").strip(), self.code_hash)
        if ok:
            self.used_at = timezone.now()
        self.save(update_fields=["attempts", "used_at"])
        return ok
