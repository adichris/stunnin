"""Thin Paystack API client (Ghana, GHS). All amounts are integers in pesewas."""

import hashlib
import hmac
import logging

import requests
from django.conf import settings

logger = logging.getLogger("stunnin.payments")


class PaystackError(Exception):
    def __init__(self, message, payload=None):
        super().__init__(message)
        self.payload = payload or {}


def _headers():
    return {"Authorization": f"Bearer {settings.PAYSTACK_SECRET_KEY}", "Content-Type": "application/json"}


def _request(method, path, **kwargs):
    if not settings.PAYSTACK_SECRET_KEY:
        raise PaystackError("PAYSTACK_SECRET_KEY is not set")
    url = settings.PAYSTACK_BASE_URL + path
    try:
        response = requests.request(method, url, headers=_headers(), timeout=settings.PAYSTACK_TIMEOUT, **kwargs)
    except requests.RequestException as exc:
        logger.warning("Paystack %s %s failed: %s", method, path, exc)
        raise PaystackError(f"Could not reach Paystack: {exc}") from exc
    try:
        body = response.json()
    except ValueError as exc:
        raise PaystackError(f"Paystack returned non-JSON (HTTP {response.status_code})") from exc
    if not response.ok or not body.get("status"):
        raise PaystackError(body.get("message") or f"Paystack error (HTTP {response.status_code})", body)
    return body.get("data")


def initialize_transaction(email, amount_pesewas, reference, callback_url, metadata=None):
    return _request(
        "POST",
        "/transaction/initialize",
        json={
            "email": email,
            "amount": int(amount_pesewas),
            "currency": "GHS",
            "reference": reference,
            "callback_url": callback_url,
            "channels": ["mobile_money", "card"],
            "metadata": metadata or {},
        },
    )


def verify_transaction(reference):
    return _request("GET", f"/transaction/verify/{reference}")


def create_momo_recipient(name, number, bank_code):
    """bank_code: MTN, VOD (Telecel Cash) or ATL (AirtelTigo Money). Number in local 0XXXXXXXXX form."""
    if number.startswith("233") and len(number) == 12:
        number = "0" + number[3:]
    return _request(
        "POST",
        "/transferrecipient",
        json={"type": "mobile_money", "name": name, "account_number": number, "bank_code": bank_code, "currency": "GHS"},
    )


def list_momo_providers():
    """Use to confirm the provider codes Paystack currently expects."""
    return _request("GET", "/bank", params={"currency": "GHS", "type": "mobile_money"})


def initiate_transfer(amount_pesewas, recipient_code, reference, reason):
    return _request(
        "POST",
        "/transfer",
        json={
            "source": "balance",
            "amount": int(amount_pesewas),
            "recipient": recipient_code,
            "reference": reference,
            "reason": reason,
            "currency": "GHS",
        },
    )


def verify_webhook(raw_body, signature):
    if not signature or not settings.PAYSTACK_SECRET_KEY:
        return False
    expected = hmac.new(settings.PAYSTACK_SECRET_KEY.encode(), raw_body, hashlib.sha512).hexdigest()
    return hmac.compare_digest(expected, signature)
