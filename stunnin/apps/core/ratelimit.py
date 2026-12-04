"""Small cache-based rate limiter (fixed window). No Redis needed: uses whatever cache is configured."""

import functools
import hashlib

from django.conf import settings
from django.core.cache import cache
from django.shortcuts import render


def client_ip(request):
    value = request.META.get(settings.CLIENT_IP_HEADER) or request.META.get("REMOTE_ADDR") or "unknown"
    return value.split(",")[0].strip()


def hit(key, limit, period):
    """Record one hit. Return True when the caller is over the limit."""
    cache_key = "rl:" + hashlib.sha256(key.encode()).hexdigest()
    added = cache.add(cache_key, 1, timeout=period)
    if added:
        return limit < 1
    try:
        count = cache.incr(cache_key)
    except ValueError:  # expired between add and incr
        cache.set(cache_key, 1, timeout=period)
        count = 1
    return count > limit


def ratelimit(scope, limit, period, key=None, methods=("POST",)):
    """View decorator. `key` is a callable(request) -> str; defaults to the client IP."""

    def decorator(view):
        @functools.wraps(view)
        def wrapped(request, *args, **kwargs):
            if request.method in methods:
                ident = key(request) if key else client_ip(request)
                if hit(f"{scope}:{ident}", limit, period):
                    return render(request, "core/rate_limited.html", status=429)
            return view(request, *args, **kwargs)

        return wrapped

    return decorator
