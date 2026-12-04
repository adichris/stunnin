import tempfile
from pathlib import Path

from .base import *  # noqa: F401,F403

DEBUG = True
SECRET_KEY = "test-secret-key"
ALLOWED_HOSTS = ["testserver", "localhost"]
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
_tmp = Path(tempfile.mkdtemp(prefix="stunnin-test-"))
MEDIA_ROOT = _tmp / "media"
PROTECTED_MEDIA_ROOT = _tmp / "protected"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage", "OPTIONS": {"location": str(MEDIA_ROOT)}},
    "protected": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
        "OPTIONS": {"location": str(PROTECTED_MEDIA_ROOT), "base_url": None},
    },
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
MEDIA_X_ACCEL = False
PAYMENTS_SIMULATOR = False
PAYSTACK_SECRET_KEY = "sk_test_dummy"
ARKESEL_API_KEY = ""
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
SITE_URL = "http://testserver"
LOGGING = {"version": 1, "disable_existing_loggers": True}
STATIC_ROOT = _tmp / "static"
STATIC_ROOT.mkdir(parents=True, exist_ok=True)
