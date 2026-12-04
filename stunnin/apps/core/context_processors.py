from django.conf import settings

from .models import config


def site(request):
    user = getattr(request, "user", None)
    artist = None
    if user is not None and user.is_authenticated:
        artist = getattr(user, "artist", None)
    return {
        "SITE_NAME": settings.SITE_NAME,
        "site_config": config(),
        "SITE_URL": settings.SITE_URL,
        "PAYMENTS_SIMULATOR_ON": settings.PAYMENTS_SIMULATOR and settings.DEBUG,
        "user_artist": artist,
        "lite_default": user.low_data_mode if user is not None and user.is_authenticated else True,
        "can_check_in": bool(
            user is not None
            and user.is_authenticated
            and (user.is_staff or user.has_perm("events.check_in_tickets"))
        ),
    }
