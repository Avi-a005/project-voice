"""Provider adapters: webhook signatures, event parsing, call instructions and
the media-stream handshake, without any network."""

from __future__ import annotations

import base64
import hashlib
import json
import time
from datetime import UTC, datetime
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.core.errors import UnprocessableError
from app.models import Campaign
from app.services.phone import parse_contacts_csv
from app.telephony.base import CallEvent, CallStatus, TelephonyError, WebhookRequest
from app.telephony.campaigns import in_window
from app.telephony.service import valid_number
from app.telephony.telnyx import TelnyxTelephony
from app.telephony.twilio import TwilioTelephony, twilio_signature
from app.telephony.vonage import VonageTelephony, e164

HTTP: Any = None  # adapters only use HTTP for REST calls, which these tests skip
SID = "AC" + "1" * 32
URL = "https://voice.example.com/api/v1/telephony/accounts/x/inbound"


def _form(params: dict[str, str]) -> bytes:
    from urllib.parse import urlencode

    return urlencode(params).encode()


def _twilio_request(params: dict[str, str], signature: str) -> WebhookRequest:
    return WebhookRequest(
        url=URL, method="POST", headers={"x-twilio-signature": signature}, body=_form(params)
    )


class FakeSocket:
    def __init__(self, *messages: Any) -> None:
        self.messages = [m if isinstance(m, str) else json.dumps(m) for m in messages]

    async def receive_text(self) -> str:
        return self.messages.pop(0)


# --- Twilio ----------------------------------------------------------------------


def test_twilio_signature_covers_url_and_every_field() -> None:
    twilio = TwilioTelephony(HTTP, SID, "secret-token")
    params = {"CallSid": "CA1", "From": "+14155550199", "To": "+14155550100"}
    good = twilio_signature("secret-token", URL, params)
    assert twilio.check_signature(_twilio_request(params, good))
    assert not twilio.check_signature(_twilio_request({**params, "To": "+1999"}, good))
    other_url = WebhookRequest(
        url=URL + "?x=1", method="POST", headers={"x-twilio-signature": good}, body=_form(params)
    )
    assert not twilio.check_signature(other_url)
    assert not twilio.check_signature(_twilio_request(params, ""))


def test_twilio_events() -> None:
    twilio = TwilioTelephony(HTTP, SID, "t")
    incoming = twilio.parse_event(
        _twilio_request(
            {
                "AccountSid": SID,
                "CallSid": "CA1",
                "From": "+14155550199",
                "To": "+14155550100",
                "CallStatus": "ringing",
                "Direction": "inbound",
            },
            "",
        )
    )
    assert incoming.incoming
    assert incoming.call_id == "CA1"
    assert incoming.status is CallStatus.RINGING
    done = twilio.parse_event(
        _twilio_request({"CallSid": "CA1", "CallStatus": "no-answer", "CallDuration": "0"}, "")
    )
    assert done.status is CallStatus.NO_ANSWER
    assert done.duration_seconds == 0
    assert not done.incoming
    with pytest.raises(TelephonyError):
        twilio.parse_event(_twilio_request({"AccountSid": "AC-other", "CallSid": "x"}, ""))


async def test_twilio_instructions_escape_urls() -> None:
    twilio = TwilioTelephony(HTTP, SID, "t")
    reply = await twilio.connect(CallEvent("CA1"), "wss://h/media/a&b")
    assert '<Stream url="wss://h/media/a&amp;b"/>' in reply.body
    assert reply.content_type == "application/xml"
    rejected = await twilio.reject(CallEvent("CA1"), "Closed <now>")
    assert "<Say>Closed &lt;now&gt;</Say><Hangup/>" in rejected.body


async def test_twilio_stream_handshake() -> None:
    twilio = TwilioTelephony(HTTP, SID, "t")
    start = {
        "event": "start",
        "streamSid": "MZ1",
        "start": {"streamSid": "MZ1", "callSid": "CA1", "accountSid": SID},
    }
    stream = await twilio.accept_stream(FakeSocket({"event": "connected"}, start))  # type: ignore[arg-type]
    assert stream.call_id == "CA1"
    assert stream.audio_packet_bytes is None
    foreign = {**start, "start": {**start["start"], "accountSid": "AC-other"}}  # type: ignore[dict-item]
    with pytest.raises(TelephonyError):
        await twilio.accept_stream(FakeSocket(foreign))  # type: ignore[arg-type]
    with pytest.raises(TelephonyError):
        await twilio.accept_stream(FakeSocket("not json"))  # type: ignore[arg-type]


# --- Telnyx ----------------------------------------------------------------------


def _telnyx() -> tuple[TelnyxTelephony, Ed25519PrivateKey]:
    key = Ed25519PrivateKey.generate()
    public = key.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    return TelnyxTelephony(HTTP, "k", "app", base64.b64encode(public).decode()), key


def _telnyx_request(key: Ed25519PrivateKey, body: dict[str, Any], age: int = 0) -> WebhookRequest:
    raw = json.dumps(body).encode()
    timestamp = str(int(time.time()) - age)
    signature = base64.b64encode(key.sign(timestamp.encode() + b"|" + raw)).decode()
    return WebhookRequest(
        url=URL,
        method="POST",
        headers={"telnyx-signature-ed25519": signature, "telnyx-timestamp": timestamp},
        body=raw,
    )


def test_telnyx_signature() -> None:
    telnyx, key = _telnyx()
    body = {"data": {"event_type": "call.answered", "payload": {}}}
    assert telnyx.check_signature(_telnyx_request(key, body))
    assert not telnyx.check_signature(_telnyx_request(key, body, age=600))
    other, _ = _telnyx()
    assert not other.check_signature(_telnyx_request(key, body))
    request = _telnyx_request(key, body)
    tampered = WebhookRequest(request.url, "POST", request.headers, request.body + b" ")
    assert not telnyx.check_signature(tampered)
    no_key = TelnyxTelephony(HTTP, "k", "app", None)
    assert not no_key.check_signature(request)


def test_telnyx_events() -> None:
    telnyx, key = _telnyx()

    def parse(kind: str, **payload: Any) -> CallEvent:
        body = {"data": {"event_type": kind, "payload": {"call_control_id": "v3:1", **payload}}}
        return telnyx.parse_event(_telnyx_request(key, body))

    assert parse("call.initiated", direction="incoming").incoming
    assert not parse("call.initiated", direction="outgoing").incoming
    assert parse("call.answered").status is CallStatus.IN_PROGRESS
    hangup = parse(
        "call.hangup",
        hangup_cause="normal_clearing",
        start_time="2026-10-04T10:00:00+00:00",
        end_time="2026-10-04T10:01:05+00:00",
    )
    assert hangup.status is CallStatus.COMPLETED
    assert hangup.duration_seconds == 65
    assert parse("call.hangup", hangup_cause="user_busy").status is CallStatus.BUSY
    weird = parse("call.hangup", hangup_cause="unallocated_number")
    assert weird.status is CallStatus.FAILED
    assert weird.error == "unallocated_number"


async def test_telnyx_stream_handshake() -> None:
    telnyx, _ = _telnyx()
    start = {
        "event": "start",
        "stream_id": "s1",
        "start": {"call_control_id": "v3:1", "media_format": {"encoding": "PCMA"}},
    }
    stream = await telnyx.accept_stream(FakeSocket({"event": "connected"}, start))  # type: ignore[arg-type]
    assert stream.call_id == "v3:1"
    bad = {**start, "start": {"media_format": {"encoding": "OPUS"}}}
    with pytest.raises(TelephonyError):
        await telnyx.accept_stream(FakeSocket(bad))  # type: ignore[arg-type]


# --- Vonage ----------------------------------------------------------------------


def _vonage_request(body: dict[str, Any], secret: str, **claims: Any) -> WebhookRequest:
    raw = json.dumps(body).encode()
    token = jwt.encode(
        {"iat": int(time.time()), "payload_hash": hashlib.sha256(raw).hexdigest(), **claims},
        secret,
        algorithm="HS256",
    )
    return WebhookRequest(URL, "POST", {"authorization": "Bearer " + token}, raw)


def test_vonage_signed_webhooks() -> None:
    secret = "s" * 40
    vonage = VonageTelephony(HTTP, "app", "not-used", secret)
    body = {"uuid": "u1", "from": "447700900199", "to": "447700900100"}
    assert vonage.check_signature(_vonage_request(body, secret))
    assert not vonage.check_signature(_vonage_request(body, "x" * 40))
    assert not vonage.check_signature(_vonage_request(body, secret, iat=int(time.time()) - 3600))
    assert not vonage.check_signature(_vonage_request(body, secret, payload_hash="0" * 64))
    assert not vonage.check_signature(WebhookRequest(URL, "POST", {}, b"{}"))


def test_vonage_events_and_numbers() -> None:
    vonage = VonageTelephony(HTTP, "app", "k", "s")
    answer = vonage.parse_event(
        WebhookRequest(URL, "POST", {}, json.dumps({"uuid": "u1", "from": "447700900199"}).encode())
    )
    assert answer.incoming
    assert answer.from_number == "+447700900199"
    event = vonage.parse_event(
        WebhookRequest(
            URL,
            "POST",
            {},
            json.dumps({"uuid": "u1", "status": "completed", "duration": "12"}).encode(),
        )
    )
    assert event.status is CallStatus.COMPLETED
    assert event.duration_seconds == 12
    assert not event.incoming
    assert e164("447700900199") == "+447700900199"
    assert e164("+1") == "+1"
    assert e164("") is None


async def test_vonage_api_token_needs_a_real_key() -> None:
    from app.providers.errors import ProviderError

    vonage = VonageTelephony(HTTP, "app", "not a pem key", "s")
    with pytest.raises(ProviderError):
        await vonage.verify()


# --- Platform helpers ------------------------------------------------------------


def test_phone_number_validation() -> None:
    assert valid_number("+1 (415) 555-0100") == "+14155550100"
    for bad in ("4155550100", "+0123456789", "+1", "+1415555010012345", "phone"):
        with pytest.raises(UnprocessableError):
            valid_number(bad)


def test_calling_window() -> None:
    campaign = Campaign(window_start=9 * 60, window_end=17 * 60, timezone="Asia/Kolkata")
    # 04:00 UTC is 09:30 in India.
    assert in_window(campaign, datetime(2026, 10, 5, 4, 0, tzinfo=UTC))
    assert not in_window(campaign, datetime(2026, 10, 5, 12, 0, tzinfo=UTC))
    night = Campaign(window_start=22 * 60, window_end=2 * 60, timezone="UTC")
    assert in_window(night, datetime(2026, 10, 5, 23, 0, tzinfo=UTC))
    assert in_window(night, datetime(2026, 10, 5, 1, 0, tzinfo=UTC))
    assert not in_window(night, datetime(2026, 10, 5, 12, 0, tzinfo=UTC))
    always = Campaign(window_start=0, window_end=0, timezone="UTC")
    assert in_window(always, datetime(2026, 10, 5, 12, 0, tzinfo=UTC))


def test_contacts_csv() -> None:
    errors: list[str] = []
    rows = parse_contacts_csv("﻿Phone,Name,customerName\n+14155550001,Ann,A. Smith\n", errors)
    assert rows == [("+14155550001", "Ann", {"customerName": "A. Smith"})]
    assert errors == []
    assert parse_contacts_csv("name\nAnn\n", errors) == []
    assert errors
