"""Twilio Programmable Voice with Media Streams.

Incoming calls hit the number's Voice URL and get TwiML that connects a
bidirectional media stream. Audio is 8 kHz mu-law in base64 JSON messages.
Webhooks are signed with X-Twilio-Signature (HMAC-SHA1 of URL + sorted form
fields, keyed with the auth token).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from typing import Any

from fastapi import WebSocket
from pipecat.serializers.twilio import TwilioFrameSerializer

from app.providers.errors import ProviderError, ProviderErrorKind
from app.providers.http import ProviderHttp
from app.telephony.base import (
    CallEvent,
    CallStatus,
    CallUrls,
    MediaStream,
    OwnedNumber,
    TelephonyError,
    TelephonyProvider,
    WebhookReply,
    WebhookRequest,
    read_json_until,
    xml_escape,
)

API = "https://api.twilio.com/2010-04-01"
STATUSES = {
    "queued": CallStatus.QUEUED,
    "initiated": CallStatus.QUEUED,
    "ringing": CallStatus.RINGING,
    "in-progress": CallStatus.IN_PROGRESS,
    "answered": CallStatus.IN_PROGRESS,
    "completed": CallStatus.COMPLETED,
    "busy": CallStatus.BUSY,
    "no-answer": CallStatus.NO_ANSWER,
    "failed": CallStatus.FAILED,
    "canceled": CallStatus.CANCELED,
}
TWIML = "application/xml"


def twilio_signature(auth_token: str, url: str, params: dict[str, str]) -> str:
    payload = url + "".join(key + params[key] for key in sorted(params))
    digest = hmac.new(auth_token.encode(), payload.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


class TwilioTelephony(TelephonyProvider):
    slug = "twilio"
    name = "Twilio"

    def __init__(self, http: ProviderHttp, account_sid: str, auth_token: str) -> None:
        self.http = http
        self.account_sid = account_sid
        self.auth_token = auth_token

    @property
    def _auth(self) -> tuple[str, str]:
        return (self.account_sid, self.auth_token)

    def _url(self, path: str) -> str:
        return API + "/Accounts/" + self.account_sid + path

    async def verify(self) -> None:
        await self.http.json("GET", self._url(".json"), auth=self._auth)

    async def list_numbers(self) -> list[OwnedNumber]:
        data = await self.http.json(
            "GET", self._url("/IncomingPhoneNumbers.json?PageSize=100"), auth=self._auth
        )
        return [
            OwnedNumber(
                number=str(item.get("phone_number") or ""),
                provider_ref=str(item.get("sid") or "") or None,
                label=str(item.get("friendly_name") or ""),
            )
            for item in data.get("incoming_phone_numbers") or []
            if item.get("phone_number")
        ]

    async def configure_number(
        self, number: OwnedNumber, inbound_url: str, events_url: str
    ) -> bool:
        if not number.provider_ref:
            return False
        await self.http.json(
            "POST",
            self._url("/IncomingPhoneNumbers/" + number.provider_ref + ".json"),
            auth=self._auth,
            data={
                "VoiceUrl": inbound_url,
                "VoiceMethod": "POST",
                "StatusCallback": events_url,
                "StatusCallbackMethod": "POST",
            },
        )
        return True

    def check_signature(self, request: WebhookRequest) -> bool:
        given = request.headers.get("x-twilio-signature", "")
        if not given:
            return False
        params = request.form() if request.method == "POST" else {}
        expected = twilio_signature(self.auth_token, request.url, params)
        return hmac.compare_digest(given, expected)

    def parse_event(self, request: WebhookRequest) -> CallEvent:
        form = request.form()
        if form.get("AccountSid") and form.get("AccountSid") != self.account_sid:
            raise TelephonyError("Webhook is for another Twilio account")
        raw = form.get("CallStatus", "")
        duration = form.get("CallDuration")
        return CallEvent(
            call_id=form.get("CallSid") or None,
            from_number=form.get("From") or None,
            to_number=form.get("To") or None,
            status=STATUSES.get(raw),
            duration_seconds=int(duration) if duration and duration.isdigit() else None,
            incoming=form.get("Direction") == "inbound" and raw == "ringing",
            error=form.get("ErrorMessage") or None,
            answered_by=_answered_by(form.get("AnsweredBy")),
        )

    async def connect(self, event: CallEvent, media_url: str) -> WebhookReply:
        twiml = (
            '<?xml version="1.0" encoding="UTF-8"?><Response><Connect>'
            '<Stream url="' + xml_escape(media_url) + '"/>'
            "</Connect></Response>"
        )
        return WebhookReply(twiml, TWIML)

    async def reject(self, event: CallEvent, message: str) -> WebhookReply:
        twiml = (
            '<?xml version="1.0" encoding="UTF-8"?><Response>'
            "<Say>" + xml_escape(message) + "</Say><Hangup/></Response>"
        )
        return WebhookReply(twiml, TWIML)

    async def place_call(
        self, to: str, from_: str, urls: CallUrls, *, detect_machine: bool = False
    ) -> str:
        form: dict[str, Any] = {
            "To": to,
            "From": from_,
            "Url": urls.answer,
            "Method": "POST",
            "StatusCallback": urls.events,
            "StatusCallbackMethod": "POST",
            "StatusCallbackEvent": ["initiated", "ringing", "answered", "completed"],
            "Timeout": "30",
        }
        if detect_machine:
            # Asynchronous AMD: the call connects at once; the result arrives later.
            form |= {
                "MachineDetection": "DetectMessageEnd",
                "AsyncAmd": "true",
                "AsyncAmdStatusCallback": urls.events,
                "AsyncAmdStatusCallbackMethod": "POST",
            }
        data = await self.http.json("POST", self._url("/Calls.json"), auth=self._auth, data=form)
        sid = data.get("sid")
        if not isinstance(sid, str) or not sid:
            raise ProviderError(ProviderErrorKind.PROTOCOL, "Twilio did not return a call id")
        return sid

    async def _redirect(self, call_id: str, twiml: str) -> None:
        """Replaces the instructions of a live call (this also ends its media stream)."""
        await self.http.json(
            "POST",
            self._url("/Calls/" + call_id + ".json"),
            auth=self._auth,
            data={
                "Twiml": '<?xml version="1.0" encoding="UTF-8"?><Response>' + twiml + "</Response>"
            },
        )

    async def transfer(self, call_id: str, to: str, caller_id: str) -> None:
        await self._redirect(
            call_id,
            '<Dial callerId="'
            + xml_escape(caller_id)
            + '"><Number>'
            + xml_escape(to)
            + "</Number></Dial>",
        )

    async def leave_message(self, call_id: str, message: str) -> None:
        await self._redirect(call_id, "<Say>" + xml_escape(message) + "</Say><Hangup/>")

    async def hang_up(self, call_id: str) -> None:
        try:
            await self.http.json(
                "POST",
                self._url("/Calls/" + call_id + ".json"),
                auth=self._auth,
                data={"Status": "completed"},
            )
        except ProviderError as exc:
            if exc.status != 404:  # already gone
                raise

    async def accept_stream(self, websocket: WebSocket) -> MediaStream:
        start = await read_json_until(websocket, "start")
        info = start.get("start") or {}
        stream_sid = start.get("streamSid") or info.get("streamSid")
        if not isinstance(stream_sid, str) or not stream_sid:
            raise TelephonyError("Twilio stream did not report a stream id")
        if info.get("accountSid") and info.get("accountSid") != self.account_sid:
            raise TelephonyError("Media stream is for another Twilio account")
        serializer = TwilioFrameSerializer(
            stream_sid,
            call_sid=info.get("callSid"),
            params=TwilioFrameSerializer.InputParams(auto_hang_up=False),
        )
        return MediaStream(serializer, info.get("callSid"))


def _answered_by(value: str | None) -> str | None:
    """Twilio AMD: human, machine_start, machine_end_beep/silence/other, fax, unknown."""
    if not value or value == "unknown":
        return None
    return "human" if value == "human" else "machine"
