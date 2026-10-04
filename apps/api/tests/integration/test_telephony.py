"""Telephony end to end against the real app: phone accounts, numbers, signed
provider webhooks (Twilio, Telnyx, Vonage), outbound calls and campaigns.

Provider REST APIs are faked (tests/integration/fake_telephony.py); webhooks are
signed exactly the way each provider signs them.
"""

from __future__ import annotations

import base64
import hashlib
import json
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select, update

from app.models import CampaignContact, PhoneCall
from app.telephony.twilio import twilio_signature
from tests.integration import fake_telephony
from tests.integration.conftest import ClientFactory, RegisterFn

PUBLIC = "https://voice.example.com/api"
UNUSED = "http://127.0.0.1:9/v1"
TOKEN = "twilio-auth-token-0123456789abcdef"
SID = "AC0123456789abcdef0123456789abcdef"
VONAGE_SECRET = "vonage-signature-secret-0123456789abcdef"


@pytest.fixture(autouse=True)
async def phone_upstreams(app: FastAPI) -> AsyncIterator[None]:
    original_http = app.state.provider_http
    settings = app.state.settings
    original_url = settings.telephony_public_url
    original_private = settings.provider_allow_private_networks
    app.state.provider_http = fake_telephony.fake_http()
    settings.telephony_public_url = PUBLIC
    settings.provider_allow_private_networks = True  # the agents' (unused) local model URLs
    yield
    app.state.provider_http = original_http
    settings.telephony_public_url = original_url
    settings.provider_allow_private_networks = original_private


async def _cred(client: AsyncClient, provider: str, values: dict[str, str]) -> str:
    body = {"provider": provider, "label": provider + "-" + uuid.uuid4().hex[:6], "values": values}
    response = await client.post("/v1/credentials", json=body)
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


async def _agent(client: AsyncClient, *, with_stt: bool = True) -> str:
    llm = await _cred(client, "openai_compatible", {"base_url": UNUSED})
    tts = await _cred(client, "openai_compatible_tts", {"base_url": UNUSED, "model": "kokoro"})
    agent = (
        await client.post("/v1/agents", json={"name": "Ava", "template": "receptionist"})
    ).json()
    config = agent["config"]
    config["llm"] = {"credential_id": llm, "model": "m"}
    config["voice"] = {"credential_id": tts, "voice_id": "af_heart"}
    if with_stt:
        stt = await _cred(client, "whisper_compatible", {"base_url": UNUSED, "model": "whisper"})
        config["stt"] = {"credential_id": stt}
    response = await client.patch("/v1/agents/" + agent["id"], json={"config": config})
    assert response.status_code == 200, response.text
    return str(agent["id"])


async def _twilio_setup(client: AsyncClient, register: RegisterFn) -> dict[str, str]:
    await register(client)
    agent = await _agent(client)
    cred = await _cred(client, "twilio", {"account_sid": SID, "auth_token": TOKEN})
    number = await client.post(
        "/v1/phone-numbers",
        json={
            "credential_id": cred,
            "number": "+1 (415) 555-0100",
            "provider_ref": "PN1",
            "inbound_agent_id": agent,
        },
    )
    assert number.status_code == 201, number.text
    return {"agent": agent, "cred": cred, "number": str(number.json()["id"])}


async def _twilio_post(
    client: AsyncClient, path: str, params: dict[str, str], token: str = TOKEN
) -> Any:
    signature = twilio_signature(token, PUBLIC + path, params)
    return await client.post(path, data=params, headers={"x-twilio-signature": signature})


async def _call(app: FastAPI, call_id: str) -> PhoneCall:
    async with app.state.sessionmaker() as db:
        call: PhoneCall | None = await db.get(PhoneCall, uuid.UUID(call_id))
        assert call is not None
        return call


# --- Accounts and numbers --------------------------------------------------------


async def test_phone_account_numbers_and_connect(
    make_client: ClientFactory, register: RegisterFn
) -> None:
    client = make_client()
    ids = await _twilio_setup(client, register)

    tested = await client.post("/v1/credentials/" + ids["cred"] + "/test")
    assert tested.status_code == 200, tested.text
    assert tested.json()["ok"] is True, tested.text
    assert tested.json()["kind"] == "telephony"

    owned = (await client.get("/v1/credentials/" + ids["cred"] + "/phone-numbers")).json()
    assert owned == [
        {"number": "+14155550100", "provider_ref": "PN1", "label": "Main", "added": True}
    ]

    number = (await client.get("/v1/phone-numbers/" + ids["number"])).json()
    assert number["number"] == "+14155550100"
    assert number["provider"] == "twilio"
    assert number["inbound_url"] == PUBLIC + "/v1/telephony/accounts/" + ids["cred"] + "/inbound"

    connected = await client.post("/v1/phone-numbers/" + ids["number"] + "/connect")
    assert connected.status_code == 200
    assert connected.json()["configured"] is True
    update_request = fake_telephony.REQUESTS[-1]
    assert update_request.url.path.endswith("/IncomingPhoneNumbers/PN1.json")
    sent = fake_telephony.form(update_request)
    assert sent["VoiceUrl"] == [number["inbound_url"]]
    assert sent["StatusCallback"] == [number["events_url"]]

    bad = await client.post(
        "/v1/phone-numbers", json={"credential_id": ids["cred"], "number": "0415 555"}
    )
    assert bad.status_code == 422
    assert bad.json()["code"] == "invalid_phone_number"
    duplicate = await client.post(
        "/v1/phone-numbers", json={"credential_id": ids["cred"], "number": "+14155550100"}
    )
    assert duplicate.status_code == 409
    llm = await _cred(client, "openai_compatible", {"base_url": UNUSED})
    not_phone = await client.post(
        "/v1/phone-numbers", json={"credential_id": llm, "number": "+14155550101"}
    )
    assert not_phone.status_code == 404

    setup = (await client.get("/v1/telephony/setup")).json()
    assert setup == {
        "public_url": PUBLIC,
        "reachable": True,
        "message": "Phone providers can reach this address.",
    }


async def test_bad_phone_credentials_fail_the_test(
    make_client: ClientFactory, register: RegisterFn
) -> None:
    client = make_client()
    await register(client)
    cred = await _cred(client, "twilio", {"account_sid": SID, "auth_token": "bad-token"})
    tested = (await client.post("/v1/credentials/" + cred + "/test")).json()
    assert tested["ok"] is False
    assert tested["error_code"] == "provider_auth"


# --- Incoming calls ----------------------------------------------------------------


async def test_twilio_incoming_call_is_verified_and_streamed(
    app: FastAPI, make_client: ClientFactory, register: RegisterFn
) -> None:
    client = make_client()
    ids = await _twilio_setup(client, register)
    path = "/v1/telephony/accounts/" + ids["cred"] + "/inbound"
    params = {
        "AccountSid": SID,
        "CallSid": "CA-in-1",
        "From": "+14155550199",
        "To": "+14155550100",
        "CallStatus": "ringing",
        "Direction": "inbound",
    }
    webhook = make_client()  # providers send no cookies or workspace header

    unsigned = await webhook.post(path, data=params)
    assert unsigned.status_code == 403
    assert unsigned.json()["code"] == "invalid_signature"
    forged = await _twilio_post(webhook, path, params, token="not-the-token")
    assert forged.status_code == 403
    tampered = await webhook.post(
        path,
        data={**params, "To": "+14155550111"},
        headers={"x-twilio-signature": twilio_signature(TOKEN, PUBLIC + path, params)},
    )
    assert tampered.status_code == 403

    answered = await _twilio_post(webhook, path, params)
    assert answered.status_code == 200, answered.text
    assert answered.headers["content-type"].startswith("application/xml")
    assert '<Connect><Stream url="wss://voice.example.com/api/v1/telephony/media/' in answered.text

    calls = (await client.get("/v1/calls")).json()
    assert len(calls) == 1
    call = calls[0]
    assert call["direction"] == "inbound"
    assert call["status"] == "ringing"
    assert call["from_number"] == "+14155550199"
    assert call["agent_id"] == ids["agent"]

    # The status callback for the call (configured on the number) closes it.
    events = "/v1/telephony/accounts/" + ids["cred"] + "/events"
    done = {**params, "CallStatus": "completed", "CallDuration": "0"}
    assert (await _twilio_post(webhook, events, done)).status_code == 200
    closed = (await client.get("/v1/calls/" + call["id"])).json()
    assert closed["status"] == "no_answer"  # the stream never connected
    assert closed["ended_at"] is not None

    # A number without an answering agent declines politely.
    await client.patch("/v1/phone-numbers/" + ids["number"], json={"inbound_agent_id": None})
    declined = await _twilio_post(webhook, path, {**params, "CallSid": "CA-in-2"})
    assert "<Say>" in declined.text
    assert "<Hangup/>" in declined.text

    unknown = await _twilio_post(
        webhook, "/v1/telephony/accounts/" + str(uuid.uuid4()) + "/inbound", params
    )
    assert unknown.status_code == 404


async def test_telnyx_incoming_call_is_answered_through_the_api(
    make_client: ClientFactory, register: RegisterFn
) -> None:
    client = make_client()
    await register(client)
    agent = await _agent(client)
    key = Ed25519PrivateKey.generate()
    public = base64.b64encode(
        key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    ).decode()
    cred = await _cred(
        client,
        "telnyx",
        {"api_key": "KEY0123456789abcdef", "connection_id": "app-1", "public_key": public},
    )
    created = await client.post(
        "/v1/phone-numbers",
        json={"credential_id": cred, "number": "+14155550100", "inbound_agent_id": agent},
    )
    assert created.status_code == 201
    event = {
        "data": {
            "event_type": "call.initiated",
            "payload": {
                "call_control_id": "v3:inbound-1",
                "direction": "incoming",
                "from": "+14155550199",
                "to": "+14155550100",
            },
        }
    }
    body = json.dumps(event).encode()
    path = "/v1/telephony/accounts/" + cred + "/inbound"

    def signed(raw: bytes, timestamp: int) -> dict[str, str]:
        signature = key.sign(str(timestamp).encode() + b"|" + raw)
        return {
            "telnyx-signature-ed25519": base64.b64encode(signature).decode(),
            "telnyx-timestamp": str(timestamp),
            "content-type": "application/json",
        }

    webhook = make_client()
    stale = await webhook.post(path, content=body, headers=signed(body, int(time.time()) - 900))
    assert stale.status_code == 403
    ok = await webhook.post(path, content=body, headers=signed(body, int(time.time())))
    assert ok.status_code == 200, ok.text
    answer = fake_telephony.REQUESTS[-1]
    assert answer.url.path == "/v2/calls/v3:inbound-1/actions/answer"
    sent = fake_telephony.body_of(answer)
    assert str(sent["stream_url"]).startswith("wss://voice.example.com/api/v1/telephony/media/")
    assert sent["stream_bidirectional_mode"] == "rtp"

    hangup = {
        "data": {
            "event_type": "call.hangup",
            "payload": {"call_control_id": "v3:inbound-1", "hangup_cause": "user_busy"},
        }
    }
    raw = json.dumps(hangup).encode()
    assert (
        await webhook.post(path, content=raw, headers=signed(raw, int(time.time())))
    ).status_code == 200
    calls = (await client.get("/v1/calls")).json()
    assert [c["status"] for c in calls] == ["busy"]


async def test_vonage_answer_webhook_returns_an_ncco(
    make_client: ClientFactory, register: RegisterFn
) -> None:
    client = make_client()
    await register(client)
    agent = await _agent(client)
    pem = (
        rsa.generate_private_key(public_exponent=65537, key_size=2048)
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        .decode()
    )
    cred = await _cred(
        client,
        "vonage",
        {"application_id": "app-1", "private_key": pem, "signature_secret": VONAGE_SECRET},
    )
    assert (await client.post("/v1/credentials/" + cred + "/test")).json()["ok"] is True
    verify = fake_telephony.REQUESTS[-1]
    claims = jwt.decode(verify.headers["authorization"][7:], options={"verify_signature": False})
    assert claims["application_id"] == "app-1"

    await client.post(
        "/v1/phone-numbers",
        json={"credential_id": cred, "number": "+447700900100", "inbound_agent_id": agent},
    )
    body = json.dumps({"uuid": "vg-in-1", "from": "447700900199", "to": "447700900100"}).encode()
    path = "/v1/telephony/accounts/" + cred + "/inbound"

    def signed(raw: bytes, secret: str) -> dict[str, str]:
        token = jwt.encode(
            {"iat": int(time.time()), "payload_hash": hashlib.sha256(raw).hexdigest()},
            secret,
            algorithm="HS256",
        )
        return {"authorization": "Bearer " + token, "content-type": "application/json"}

    webhook = make_client()
    forged = await webhook.post(path, content=body, headers=signed(body, "x" * 40))
    assert forged.status_code == 403
    swapped = await webhook.post(path, content=body + b" ", headers=signed(body, VONAGE_SECRET))
    assert swapped.status_code == 403  # body does not match the signed hash
    ok = await webhook.post(path, content=body, headers=signed(body, VONAGE_SECRET))
    assert ok.status_code == 200, ok.text
    ncco = ok.json()
    assert ncco[0]["action"] == "connect"
    endpoint = ncco[0]["endpoint"][0]
    assert endpoint["type"] == "websocket"
    assert endpoint["content-type"] == "audio/l16;rate=16000"
    calls = (await client.get("/v1/calls")).json()
    assert calls[0]["from_number"] == "+447700900199"


# --- Outbound calls ----------------------------------------------------------------


async def test_outbound_call_lifecycle(
    app: FastAPI, make_client: ClientFactory, register: RegisterFn
) -> None:
    client = make_client()
    ids = await _twilio_setup(client, register)
    placed = await client.post(
        "/v1/calls",
        json={"agent_id": ids["agent"], "phone_number_id": ids["number"], "to": "+14155550142"},
    )
    assert placed.status_code == 201, placed.text
    call = placed.json()
    assert call["status"] == "queued"
    assert call["direction"] == "outbound"
    dial = fake_telephony.form(fake_telephony.REQUESTS[-1])
    assert dial["To"] == ["+14155550142"]
    assert dial["From"] == ["+14155550100"]
    assert dial["Url"] == [PUBLIC + "/v1/telephony/calls/" + call["id"] + "/answer"]
    assert dial["StatusCallbackEvent"] == ["initiated", "ringing", "answered", "completed"]
    stored = await _call(app, call["id"])
    assert stored.provider_call_id == "CA1"

    webhook = make_client()
    base = "/v1/telephony/calls/" + call["id"]
    params = {"AccountSid": SID, "CallSid": "CA1", "CallStatus": "in-progress"}
    answer = await _twilio_post(webhook, base + "/answer", params)
    assert "<Stream url=" in answer.text
    other = await _twilio_post(webhook, base + "/events", {**params, "CallSid": "CA999"})
    assert other.status_code == 403  # a webhook for another call cannot touch this one

    await _twilio_post(webhook, base + "/events", params)
    assert (await _call(app, call["id"])).answered_at is not None
    await _twilio_post(
        webhook, base + "/events", {**params, "CallStatus": "completed", "CallDuration": "42"}
    )
    finished = (await client.get("/v1/calls/" + call["id"])).json()
    assert finished["status"] == "completed"
    assert finished["duration_seconds"] == 42

    fake_telephony.STATE["fail_dial"] = True
    failed = await client.post(
        "/v1/calls",
        json={"agent_id": ids["agent"], "phone_number_id": ids["number"], "to": "+14155550143"},
    )
    assert failed.status_code == 502
    latest = (await client.get("/v1/calls")).json()[0]
    assert latest["status"] == "failed"
    assert "unverified" in latest["error"]


async def test_hang_up_a_ringing_call(make_client: ClientFactory, register: RegisterFn) -> None:
    client = make_client()
    ids = await _twilio_setup(client, register)
    call = (
        await client.post(
            "/v1/calls",
            json={"agent_id": ids["agent"], "phone_number_id": ids["number"], "to": "+14155550142"},
        )
    ).json()
    ended = await client.post("/v1/calls/" + call["id"] + "/hangup")
    assert ended.status_code == 200
    assert ended.json()["status"] == "canceled"
    assert fake_telephony.form(fake_telephony.REQUESTS[-1])["Status"] == ["completed"]


# --- Campaigns ---------------------------------------------------------------------


async def test_campaign_dials_with_limits_and_retries(
    app: FastAPI, make_client: ClientFactory, register: RegisterFn
) -> None:
    client = make_client()
    ids = await _twilio_setup(client, register)
    created = await client.post(
        "/v1/campaigns",
        json={
            "name": "Renewals",
            "agent_id": ids["agent"],
            "phone_number_id": ids["number"],
            "max_concurrent": 2,
            "max_attempts": 2,
            "retry_minutes": 10,
            "window_start": 0,
            "window_end": 0,
        },
    )
    assert created.status_code == 201, created.text
    campaign = created.json()["id"]
    early = await client.post("/v1/campaigns/" + campaign + "/start")
    assert early.status_code == 422
    assert early.json()["code"] == "no_contacts"

    csv = "\n".join(
        [
            "phone,Name,plan",
            "+14155550001,Ann,gold",
            "+14155550002,Bo,",
            "+14155550003,Cy,silver",
            "+14155550001,Ann,gold",
            "not-a-number,Dee,",
        ]
    )
    added = (await client.post("/v1/campaigns/" + campaign + "/contacts", json={"csv": csv})).json()
    assert added["added"] == 3
    assert added["skipped"] == 1
    assert len(added["errors"]) == 1
    contacts = (await client.get("/v1/campaigns/" + campaign + "/contacts")).json()
    assert contacts[0]["name"] == "Ann"
    assert contacts[0]["variables"] == {"plan": "gold"}

    started = await client.post("/v1/campaigns/" + campaign + "/start")
    assert started.json()["status"] == "running"
    dialer = app.state.campaign_dialer
    assert await dialer.tick() == 2  # max_concurrent
    assert await dialer.tick() == 0

    calls = {
        c["to_number"]: c for c in (await client.get("/v1/calls?campaign_id=" + campaign)).json()
    }
    webhook = make_client()

    async def report(number: str, *statuses: str) -> None:
        call = calls[number]
        stored = await _call(app, call["id"])
        for raw in statuses:
            params = {
                "AccountSid": SID,
                "CallSid": stored.provider_call_id or "",
                "CallStatus": raw,
            }
            response = await _twilio_post(
                webhook, "/v1/telephony/calls/" + call["id"] + "/events", params
            )
            assert response.status_code == 200, response.text

    await report("+14155550001", "busy")
    await report("+14155550002", "in-progress", "completed")
    counts = (await client.get("/v1/campaigns/" + campaign)).json()["contacts"]
    assert counts == {"pending": 2, "calling": 0, "done": 1, "failed": 0, "canceled": 0}

    assert await dialer.tick() == 1  # Ann waits for her retry; Cy is called
    async with app.state.sessionmaker() as db:
        await db.execute(
            update(CampaignContact)
            .where(CampaignContact.phone == "+14155550001")
            .values(next_attempt_at=datetime.now(UTC) - timedelta(minutes=1))
        )
        await db.commit()
    assert await dialer.tick() == 1  # Ann's second attempt
    calls = {
        c["to_number"]: c
        for c in reversed((await client.get("/v1/calls?campaign_id=" + campaign)).json())
    }
    await report("+14155550001", "no-answer")
    await report("+14155550003", "in-progress", "completed")
    assert await dialer.tick() == 0
    final = (await client.get("/v1/campaigns/" + campaign)).json()
    assert final["status"] == "completed"
    assert final["contacts"] == {"pending": 0, "calling": 0, "done": 2, "failed": 1, "canceled": 0}
    async with app.state.sessionmaker() as db:
        ann = await db.scalar(
            select(CampaignContact).where(CampaignContact.phone == "+14155550001")
        )
        assert ann is not None
        assert ann.attempts == 2
        assert ann.last_outcome == "no_answer"


async def test_campaign_needs_a_voice_ready_agent_and_can_be_canceled(
    make_client: ClientFactory, register: RegisterFn
) -> None:
    client = make_client()
    ids = await _twilio_setup(client, register)
    half_ready = await _agent(client, with_stt=False)
    campaign = (
        await client.post(
            "/v1/campaigns",
            json={"name": "C", "agent_id": half_ready, "phone_number_id": ids["number"]},
        )
    ).json()["id"]
    await client.post(
        "/v1/campaigns/" + campaign + "/contacts", json={"contacts": [{"phone": "+14155550001"}]}
    )
    refused = await client.post("/v1/campaigns/" + campaign + "/start")
    assert refused.status_code == 422
    assert refused.json()["code"] == "voice_not_configured"
    canceled = await client.post("/v1/campaigns/" + campaign + "/cancel")
    assert canceled.json()["status"] == "canceled"
    assert canceled.json()["contacts"]["canceled"] == 1
    bad_tz = await client.post(
        "/v1/campaigns",
        json={
            "name": "C",
            "agent_id": half_ready,
            "phone_number_id": ids["number"],
            "timezone": "Mars/Base",
        },
    )
    assert bad_tz.status_code == 422


async def test_phone_data_is_isolated_between_workspaces(
    make_client: ClientFactory, register: RegisterFn
) -> None:
    owner = make_client()
    ids = await _twilio_setup(owner, register)
    call = (
        await owner.post(
            "/v1/calls",
            json={"agent_id": ids["agent"], "phone_number_id": ids["number"], "to": "+14155550142"},
        )
    ).json()
    other = make_client()
    await register(other, email="eve@example.com", name="Eve")
    assert (await other.get("/v1/phone-numbers")).json() == []
    assert (await other.get("/v1/phone-numbers/" + ids["number"])).status_code == 404
    assert (await other.get("/v1/calls/" + call["id"])).status_code == 404
    assert (await other.post("/v1/calls/" + call["id"] + "/hangup")).status_code == 404
    stolen = await other.post(
        "/v1/phone-numbers", json={"credential_id": ids["cred"], "number": "+14155550109"}
    )
    assert stolen.status_code == 404
