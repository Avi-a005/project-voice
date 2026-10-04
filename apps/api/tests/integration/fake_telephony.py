"""Fake Twilio, Telnyx and Vonage REST APIs for integration tests.

They answer like the real services for the calls the platform makes, record
every request, and reject credentials containing "bad".
"""

from __future__ import annotations

import base64
import json
from urllib.parse import parse_qsl

import httpx

from app.providers.http import ProviderHttp, allow_all
from tests.integration import fake_providers

REQUESTS: list[httpx.Request] = []
STATE = {"next": 0, "fail_dial": False}


def _bad_auth(request: httpx.Request) -> bool:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("basic "):
        header = base64.b64decode(header[6:]).decode()
    return "bad" in header


def form(request: httpx.Request) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for key, value in parse_qsl(request.content.decode()):
        result.setdefault(key, []).append(value)
    return result


def _next_id(prefix: str) -> str:
    STATE["next"] = int(STATE["next"]) + 1
    return prefix + str(STATE["next"])


def handler(request: httpx.Request) -> httpx.Response:
    host, path = request.url.host, request.url.path
    if host not in ("api.twilio.com", "api.telnyx.com", "api.nexmo.com"):
        return fake_providers.handler(request)
    REQUESTS.append(request)
    if _bad_auth(request):
        return httpx.Response(401, json={"message": "Authentication failed"})
    if host == "api.twilio.com":
        if path.endswith("/Calls.json"):
            if STATE["fail_dial"]:
                return httpx.Response(400, json={"message": "The number is unverified"})
            return httpx.Response(201, json={"sid": _next_id("CA")})
        if path.endswith("/IncomingPhoneNumbers.json"):
            numbers = [{"sid": "PN1", "phone_number": "+14155550100", "friendly_name": "Main"}]
            return httpx.Response(200, json={"incoming_phone_numbers": numbers})
        return httpx.Response(200, json={"sid": "ok", "status": "active"})
    if host == "api.telnyx.com":
        if path == "/v2/calls" and request.method == "POST":
            return httpx.Response(200, json={"data": {"call_control_id": _next_id("v3:")}})
        return httpx.Response(200, json={"data": {}})
    if path == "/v1/calls" and request.method == "POST":
        return httpx.Response(201, json={"uuid": _next_id("vg-"), "status": "started"})
    return httpx.Response(200, json={"_embedded": {"calls": []}})


def fake_http() -> ProviderHttp:
    REQUESTS.clear()
    STATE.update(next=0, fail_dial=False)
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return ProviderHttp(client, allow_all)


def body_of(request: httpx.Request) -> dict[str, object]:
    data: dict[str, object] = json.loads(request.content)
    return data
