from __future__ import annotations

import enum
import json

import httpx


class ProviderErrorKind(enum.StrEnum):
    AUTH = "auth"  # invalid or unauthorized credential
    RATE_LIMITED = "rate_limited"
    INVALID_REQUEST = "invalid_request"  # bad model/voice/parameters
    UNAVAILABLE = "unavailable"  # 5xx, connection failure
    TIMEOUT = "timeout"
    BLOCKED = "blocked"  # rejected by the egress policy
    PROTOCOL = "protocol"  # unexpected response shape


class ProviderError(Exception):
    def __init__(self, kind: ProviderErrorKind, message: str, status: int | None = None) -> None:
        self.kind = kind
        self.message = message[:500]
        self.status = status
        super().__init__(f"{kind}: {self.message}")


def _extract_message(response: httpx.Response) -> str:
    """Best-effort human message from a provider error body (never the request)."""
    try:
        body = json.loads(response.content[:4096] or b"{}")
    except ValueError:
        return response.reason_phrase or "error"
    candidates = [
        body.get("error", {}).get("message") if isinstance(body.get("error"), dict) else None,
        body.get("error") if isinstance(body.get("error"), str) else None,
        body.get("message"),
        body.get("detail") if isinstance(body.get("detail"), str) else None,
        body.get("err_msg"),
    ]
    detail = body.get("detail")
    if isinstance(detail, dict):
        candidates.append(detail.get("message"))
    for candidate in candidates:
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return response.reason_phrase or "error"


def error_from_response(response: httpx.Response) -> ProviderError:
    status = response.status_code
    message = _extract_message(response)
    if status in (401, 403):
        kind = ProviderErrorKind.AUTH
    elif status == 429:
        kind = ProviderErrorKind.RATE_LIMITED
    elif 400 <= status < 500:
        kind = ProviderErrorKind.INVALID_REQUEST
    else:
        kind = ProviderErrorKind.UNAVAILABLE
    return ProviderError(kind, message, status)
