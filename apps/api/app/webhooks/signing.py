"""Webhook signatures.

Each delivery carries three headers:

    PV-Webhook-Id: <event id>              (the same for every retry)
    PV-Webhook-Timestamp: <unix seconds>   (when this attempt was sent)
    PV-Webhook-Signature: v1=<hex>         (HMAC-SHA256 of "id.timestamp.body")

Receivers recompute the HMAC with their endpoint secret, compare in constant
time, and reject timestamps older than a few minutes (replay protection).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time

SECRET_PREFIX = "whsec_"  # noqa: S105 - a public prefix, not a secret
SIGNATURE_VERSION = "v1"
DEFAULT_TOLERANCE_SECONDS = 300


def new_secret() -> str:
    return SECRET_PREFIX + secrets.token_urlsafe(32)


def signature(secret: str, event_id: str, timestamp: int, body: bytes) -> str:
    message = event_id.encode() + b"." + str(timestamp).encode() + b"." + body
    digest = hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
    return SIGNATURE_VERSION + "=" + digest


def verify(
    secret: str,
    event_id: str,
    timestamp: str,
    body: bytes,
    header: str,
    *,
    tolerance: int = DEFAULT_TOLERANCE_SECONDS,
    now: float | None = None,
) -> bool:
    """Reference verifier (the SDKs implement the same check)."""
    if not timestamp.isdigit():
        return False
    if abs((now if now is not None else time.time()) - int(timestamp)) > tolerance:
        return False
    expected = signature(secret, event_id, int(timestamp), body)
    # A header may carry several signatures (during secret rotation), space-separated.
    return any(hmac.compare_digest(expected, given) for given in header.split())
