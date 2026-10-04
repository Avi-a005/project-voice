"""Fetches web pages for knowledge bases (first import and scheduled re-imports).

Requests go through the tool egress policy: pinned connections, each redirect
re-checked, bounded size and time.
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from app.core.pinned import EgressBlockedError, SharedTransport
from app.knowledge.extract import Extracted, ExtractionError, extract_text, html_to_text

MAX_PAGE_BYTES = 5_000_000
FETCH_TIMEOUT = 15.0
USER_AGENT = "project-voice-knowledge/1.0"


class FetchError(Exception):
    """The page could not be imported. `code` maps to the API error code."""

    def __init__(self, code: str, message: str, *, upstream: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.upstream = upstream  # the remote site failed (502), not the request (422)


@dataclass(frozen=True, slots=True)
class Page:
    extracted: Extracted
    content_type: str | None
    size_bytes: int


async def fetch_page(transport: httpx.AsyncBaseTransport, url: str) -> Page:
    body = b""
    try:
        async with (
            httpx.AsyncClient(
                transport=SharedTransport(transport),
                follow_redirects=True,
                max_redirects=3,
                timeout=FETCH_TIMEOUT,
                headers={"user-agent": USER_AGENT, "accept": "text/html, text/plain;q=0.9"},
            ) as client,
            client.stream("GET", url) as response,
        ):
            if response.status_code >= 400:
                raise FetchError(
                    "fetch_failed",
                    "The page returned HTTP " + str(response.status_code),
                    upstream=True,
                )
            content_type = response.headers.get("content-type", "")
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > MAX_PAGE_BYTES:
                    raise FetchError("too_large", "The page is larger than 5 MB")
            final_url = str(response.url)
            encoding = response.encoding or "utf-8"
    except EgressBlockedError as exc:
        raise FetchError("egress_blocked", str(exc)) from exc
    except httpx.HTTPError as exc:
        raise FetchError(
            "fetch_failed", "Could not fetch the page (" + type(exc).__name__ + ")", upstream=True
        ) from exc
    try:
        if "html" in content_type or not content_type:
            extracted = html_to_text(body.decode(encoding, errors="replace"))
        else:
            extracted = extract_text(body, final_url.rsplit("/", 1)[-1] or "page", content_type)
    except ExtractionError as exc:
        raise FetchError("unreadable_file", str(exc)) from exc
    if not extracted.text.strip():
        raise FetchError("unreadable_file", "No text found on the page")
    return Page(extracted, content_type.split(";")[0] or None, len(body))
