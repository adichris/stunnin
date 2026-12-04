"""Arkesel SMS API v2 client. Never raises: an SMS problem must not break a request or webhook."""

import logging

import requests
from django.conf import settings
from django.db import transaction

from apps.core.models import config
from apps.core.phone import try_normalize
from apps.core.ratelimit import hit

from .models import SmsMessage

logger = logging.getLogger(__name__)
TIMEOUT = 10


def send_sms(to, message, purpose=""):
    phone = try_normalize(to)
    if not phone:
        logger.warning("SMS not sent: bad number %r", to)
        return None
    message = message.strip()
    if len(message) > 160:
        logger.info("SMS for %s is %s characters (more than one part)", purpose, len(message))
    try:
        cfg = config()
        if hit(f"sms:{phone}", cfg.sms_rate_limit_per_hour, 3600):
            return SmsMessage.objects.create(
                to=phone, message=message, purpose=purpose, status=SmsMessage.Status.FAILED,
                provider_response={"error": "rate_limited"},
            )
        if not settings.ARKESEL_API_KEY or not cfg.sms_enabled:
            print(f"[SMS to {phone}] {message}")  # noqa: T201 - development fallback
            return SmsMessage.objects.create(to=phone, message=message, purpose=purpose, status=SmsMessage.Status.LOGGED)
        try:
            response = requests.post(
                settings.ARKESEL_URL,
                json={"sender": cfg.sms_sender_id, "message": message, "recipients": [phone]},
                headers={"api-key": settings.ARKESEL_API_KEY, "Accept": "application/json"},
                timeout=TIMEOUT,
            )
            try:
                body = response.json()
            except ValueError:
                body = {"raw": response.text[:500]}
            ok = response.ok and str(body.get("status", "")).lower() == "success"
            status = SmsMessage.Status.SENT if ok else SmsMessage.Status.FAILED
        except requests.RequestException as exc:
            body, status = {"error": str(exc)[:500]}, SmsMessage.Status.FAILED
        if status == SmsMessage.Status.FAILED:
            logger.warning("SMS to %s failed: %s", phone, body)
        return SmsMessage.objects.create(to=phone, message=message, purpose=purpose, status=status, provider_response=body)
    except Exception:  # noqa: BLE001 - last line of defence
        logger.exception("SMS sending crashed")
        return None


def queue_sms(to, message, purpose=""):
    """Send after the current transaction commits (or now, outside a transaction)."""
    if not to:
        return
    transaction.on_commit(lambda: send_sms(to, message, purpose))
