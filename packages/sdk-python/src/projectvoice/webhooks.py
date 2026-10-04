"""Verify webhook deliveries.

>>> from projectvoice.webhooks import construct_event
>>> event = construct_event(request.body, request.headers, secret="whsec_...")
>>> if event["type"] == "call.ended": ...

Pass the raw request body (bytes, exactly as received): re-serialized JSON
does not match the signature.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import Mapping
from typing import Any

from projectvoice._errors import ProjectVoiceError

DEFAULT_TOLERANCE_SECONDS = 300


class WebhookVerificationError(ProjectVoiceError):
    """The delivery is not authentic, was altered, or is too old."""


def signature(secret: str, event_id: str, timestamp: int, body: bytes) -> str:
    message = event_id.encode() + b"." + str(timestamp).encode() + b"." + body
    return "v1=" + hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def _header(headers: Mapping[str, str], name: str) -> str:
    for key, value in headers.items():
        if key.lower() == name:
            return value
    raise WebhookVerificationError("Missing header " + name)


def construct_event(
    payload: bytes | str,
    headers: Mapping[str, str],
    secret: str,
    *,
    tolerance: int = DEFAULT_TOLERANCE_SECONDS,
) -> dict[str, Any]:
    """Checks the signature and age of a delivery and returns the event."""
    body = payload.encode() if isinstance(payload, str) else payload
    event_id = _header(headers, "pv-webhook-id")
    timestamp = _header(headers, "pv-webhook-timestamp")
    given = _header(headers, "pv-webhook-signature")
    if not timestamp.isdigit():
        raise WebhookVerificationError("Invalid timestamp")
    if abs(time.time() - int(timestamp)) > tolerance:
        raise WebhookVerificationError("Timestamp outside the tolerance (possible replay)")
    expected = signature(secret, event_id, int(timestamp), body)
    if not any(hmac.compare_digest(expected, candidate) for candidate in given.split()):
        raise WebhookVerificationError("Signature mismatch")
    event: dict[str, Any] = json.loads(body)
    if event.get("id") != event_id:
        raise WebhookVerificationError("Event id does not match the header")
    return event
