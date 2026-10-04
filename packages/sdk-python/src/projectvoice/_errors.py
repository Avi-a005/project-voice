"""Errors raised by the SDK. API errors carry the server's problem details."""

from __future__ import annotations

from typing import Any

import httpx


class ProjectVoiceError(Exception):
    """Base class for every SDK error."""


class APIConnectionError(ProjectVoiceError):
    """The API could not be reached (network error or timeout)."""


class APIError(ProjectVoiceError):
    """The API answered with an error (RFC 9457 problem details)."""

    def __init__(
        self,
        status: int,
        code: str,
        detail: str,
        *,
        request_id: str | None = None,
        body: Any = None,
        headers: httpx.Headers | None = None,
    ) -> None:
        super().__init__(f"{status} {code}: {detail}")
        self.status = status
        self.code = code
        self.detail = detail
        self.request_id = request_id
        self.body = body
        self.headers = headers


class BadRequestError(APIError):
    """400"""


class AuthenticationError(APIError):
    """401: missing, invalid or revoked API key."""


class PermissionDeniedError(APIError):
    """403: the key's role is not allowed to do this."""


class NotFoundError(APIError):
    """404"""


class ConflictError(APIError):
    """409"""


class ValidationError(APIError):
    """422: the request was understood but is not valid. `body["errors"]` lists fields."""


class RateLimitError(APIError):
    """429: slow down; `retry_after` says for how many seconds."""

    @property
    def retry_after(self) -> int | None:
        value = self.headers.get("retry-after", "") if self.headers is not None else ""
        return int(value) if value.isdigit() else None


class ServerError(APIError):
    """5xx: the platform or an upstream provider failed."""


_BY_STATUS: dict[int, type[APIError]] = {
    400: BadRequestError,
    401: AuthenticationError,
    403: PermissionDeniedError,
    404: NotFoundError,
    409: ConflictError,
    422: ValidationError,
    429: RateLimitError,
}


def error_for_response(response: httpx.Response) -> APIError:
    try:
        body: Any = response.json()
    except ValueError:
        body = None
    problem = body if isinstance(body, dict) else {}
    cls = _BY_STATUS.get(response.status_code) or (
        ServerError if response.status_code >= 500 else APIError
    )
    return cls(
        response.status_code,
        str(problem.get("code") or "http_" + str(response.status_code)),
        str(problem.get("detail") or response.reason_phrase or "Request failed"),
        request_id=problem.get("request_id") or response.headers.get("x-request-id"),
        body=body,
        headers=response.headers,
    )
