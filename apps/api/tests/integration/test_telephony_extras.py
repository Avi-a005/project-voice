"""Answering-machine handling in campaigns, call transfer and voicemail commands."""

from __future__ import annotations

import json

import httpx
from fastapi import FastAPI

from app.providers.http import ProviderHttp, allow_all
from app.telephony.base import HANGUP_AFTER_SPEAK
from app.telephony.telnyx import TelnyxTelephony
from app.telephony.twilio import TwilioTelephony
from app.telephony.vonage import VonageTelephony
from tests.integration import fake_telephony
from tests.integration.conftest import ClientFactory, RegisterFn
from tests.integration.test_telephony import (  # noqa: F401 (phone_upstreams is autouse)
    SID,
    _call,
    _twilio_post,
    _twilio_setup,
    phone_upstreams,
)


async def _campaign(client: httpx.AsyncClient, ids: dict[str, str], **extra: object) -> str:
    created = await client.post(
        "/v1/campaigns",
        json={
            "name": "Reminders",
            "agent_id": ids["agent"],
            "phone_number_id": ids["number"],
            "window_start": 0,
            "window_end": 0,
            "retry_minutes": 10,
            **extra,
        },
    )
    assert created.status_code == 201, created.text
    campaign = str(created.json()["id"])
    await client.post(f"/v1/campaigns/{campaign}/contacts", json={"csv": "phone\n+14155550001"})
    assert (await client.post(f"/v1/campaigns/{campaign}/start")).json()["status"] == "running"
    return campaign


def _twilio_calls() -> list[httpx.Request]:
    return [
        r
        for r in fake_telephony.REQUESTS
        if r.url.path.endswith(".json") and "/Calls" in r.url.path
    ]


async def test_campaign_hangs_up_on_machines_and_retries(
    app: FastAPI, make_client: ClientFactory, register: RegisterFn
) -> None:
    client = make_client()
    ids = await _twilio_setup(client, register)
    missing = await client.post(
        "/v1/campaigns",
        json={
            "name": "x",
            "agent_id": ids["agent"],
            "phone_number_id": ids["number"],
            "voicemail_action": "leave_message",
        },
    )
    assert missing.status_code == 422
    campaign = await _campaign(client, ids, voicemail_action="hang_up")
    assert await app.state.campaign_dialer.tick() == 1
    dial = fake_telephony.form(_twilio_calls()[-1])
    assert dial["MachineDetection"] == ["DetectMessageEnd"]
    assert dial["AsyncAmd"] == ["true"]

    call = (await client.get(f"/v1/calls?campaign_id={campaign}")).json()[0]
    stored = await _call(app, call["id"])
    events = f"/v1/telephony/calls/{call['id']}/events"
    webhook = make_client()
    base = {"AccountSid": SID, "CallSid": stored.provider_call_id or ""}
    await _twilio_post(webhook, events, {**base, "CallStatus": "in-progress"})
    amd = await _twilio_post(webhook, events, {**base, "AnsweredBy": "machine_end_beep"})
    assert amd.status_code == 200, amd.text
    hangup = fake_telephony.form(_twilio_calls()[-1])
    assert hangup == {"Status": ["completed"]}
    await _twilio_post(webhook, events, {**base, "CallStatus": "completed"})

    detail = (await client.get(f"/v1/calls/{call['id']}")).json()
    assert detail["answered_by"] == "machine"
    contacts = (await client.get(f"/v1/campaigns/{campaign}/contacts")).json()
    assert contacts[0]["status"] == "pending"  # retried later to reach a person
    assert contacts[0]["last_outcome"] == "voicemail"


async def test_campaign_leaves_a_message(
    app: FastAPI, make_client: ClientFactory, register: RegisterFn
) -> None:
    client = make_client()
    ids = await _twilio_setup(client, register)
    campaign = await _campaign(
        client, ids, voicemail_action="leave_message", voicemail_message="Your order is ready."
    )
    await app.state.campaign_dialer.tick()
    call = (await client.get(f"/v1/calls?campaign_id={campaign}")).json()[0]
    stored = await _call(app, call["id"])
    events = f"/v1/telephony/calls/{call['id']}/events"
    base = {"AccountSid": SID, "CallSid": stored.provider_call_id or ""}
    webhook = make_client()
    await _twilio_post(webhook, events, {**base, "AnsweredBy": "machine_end_silence"})
    twiml = fake_telephony.form(_twilio_calls()[-1])["Twiml"][0]
    assert "<Say>Your order is ready.</Say><Hangup/>" in twiml
    await _twilio_post(webhook, events, {**base, "CallStatus": "completed"})
    contacts = (await client.get(f"/v1/campaigns/{campaign}/contacts")).json()
    assert (contacts[0]["status"], contacts[0]["last_outcome"]) == ("done", "voicemail_left")

    # A person answering changes nothing: the agent talks.
    human = await client.get(f"/v1/calls/{call['id']}")
    assert human.json()["answered_by"] == "machine"


async def test_provider_transfer_and_message_commands() -> None:
    sent: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        request.read()
        sent.append(request)
        return httpx.Response(200, json={"data": {}})

    http = ProviderHttp(httpx.AsyncClient(transport=httpx.MockTransport(record)), allow_all)
    twilio = TwilioTelephony(http, SID, "token")
    await twilio.transfer("CA1", "+14155550999", "+14155550100")
    twiml = fake_telephony.form(sent[-1])["Twiml"][0]
    assert '<Dial callerId="+14155550100"><Number>+14155550999</Number></Dial>' in twiml

    telnyx = TelnyxTelephony(http, "KEY", "conn", "pubkey")
    await telnyx.transfer("v3:1", "+14155550999", "+14155550100")
    assert sent[-1].url.path == "/v2/calls/v3:1/actions/transfer"
    assert json.loads(sent[-1].content) == {"to": "+14155550999", "from": "+14155550100"}
    await telnyx.leave_message("v3:1", "Hello")
    speak = json.loads(sent[-1].content)
    assert sent[-1].url.path == "/v2/calls/v3:1/actions/speak"
    import base64

    assert base64.b64decode(speak["client_state"]).decode() == HANGUP_AFTER_SPEAK

    vonage = VonageTelephony.__new__(VonageTelephony)
    vonage.http = http
    vonage._token = lambda: "jwt"  # type: ignore[method-assign]
    await vonage.transfer("vg-1", "+14155550999", "+14155550100")
    body = json.loads(sent[-1].content)
    assert body["action"] == "transfer"
    assert body["destination"]["ncco"][0]["endpoint"] == [
        {"type": "phone", "number": "14155550999"}
    ]
