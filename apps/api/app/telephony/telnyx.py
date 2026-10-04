"""Telnyx Call Control with media streaming.

Incoming calls arrive as `call.initiated` events on the Call Control
application's webhook; the platform answers through the REST API and asks for
a bidirectional media stream (8 kHz PCMU). Webhooks are signed with Ed25519
(`telnyx-signature-ed25519` over "timestamp|body", checked with the account's
public key).
"""

from __future__ import annotations

import base64
import binascii
import time
from datetime import datetime
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import WebSocket
from pipecat.serializers.telnyx import TelnyxFrameSerializer

from app.providers.errors import ProviderError, ProviderErrorKind
from app.providers.http import ProviderHttp
from app.telephony.base import (
    HANGUP_AFTER_SPEAK,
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
)

API = "https://api.telnyx.com/v2"
SIGNATURE_TOLERANCE_SECONDS = 300
STREAM = {
    "stream_track": "inbound_track",
    "stream_bidirectional_mode": "rtp",
    "stream_bidirectional_codec": "PCMU",
}
HANGUP_CAUSES = {
    "normal_clearing": CallStatus.COMPLETED,
    "user_busy": CallStatus.BUSY,
    "call_rejected": CallStatus.BUSY,
    "timeout": CallStatus.NO_ANSWER,
    "no_answer": CallStatus.NO_ANSWER,
    "originator_cancel": CallStatus.CANCELED,
}


def _duration(payload: dict[str, Any]) -> int | None:
    try:
        start = datetime.fromisoformat(str(payload["start_time"]))
        end = datetime.fromisoformat(str(payload["end_time"]))
    except (KeyError, ValueError):
        return None
    return max(0, round((end - start).total_seconds()))


class TelnyxTelephony(TelephonyProvider):
    slug = "telnyx"
    name = "Telnyx"

    def __init__(
        self, http: ProviderHttp, api_key: str, connection_id: str, public_key: str | None
    ) -> None:
        self.http = http
        self.api_key = api_key
        self.connection_id = connection_id
        self.public_key = public_key

    @property
    def _headers(self) -> dict[str, str]:
        return {"authorization": "Bearer " + self.api_key}

    async def _post(self, path: str, body: dict[str, Any]) -> Any:
        return await self.http.json("POST", API + path, headers=self._headers, json=body)

    async def verify(self) -> None:
        await self.http.json(
            "GET",
            API + "/call_control_applications/" + self.connection_id,
            headers=self._headers,
        )

    async def list_numbers(self) -> list[OwnedNumber]:
        data = await self.http.json(
            "GET", API + "/phone_numbers?page[size]=100", headers=self._headers
        )
        return [
            OwnedNumber(
                number=str(item.get("phone_number") or ""),
                provider_ref=str(item.get("id") or "") or None,
                label=str(item.get("connection_name") or ""),
            )
            for item in data.get("data") or []
            if item.get("phone_number")
        ]

    async def configure_number(
        self, number: OwnedNumber, inbound_url: str, events_url: str
    ) -> bool:
        # Calls to the number go to the Call Control application, whose webhook
        # receives every event (incoming calls included).
        await self.http.json(
            "PATCH",
            API + "/call_control_applications/" + self.connection_id,
            headers=self._headers,
            json={"webhook_event_url": inbound_url},
        )
        if number.provider_ref:
            await self.http.json(
                "PATCH",
                API + "/phone_numbers/" + number.provider_ref,
                headers=self._headers,
                json={"connection_id": self.connection_id},
            )
        return True

    def check_signature(self, request: WebhookRequest) -> bool:
        signature = request.headers.get("telnyx-signature-ed25519", "")
        timestamp = request.headers.get("telnyx-timestamp", "")
        if not (self.public_key and signature and timestamp.isdigit()):
            return False
        if abs(time.time() - int(timestamp)) > SIGNATURE_TOLERANCE_SECONDS:
            return False
        try:
            key = Ed25519PublicKey.from_public_bytes(base64.b64decode(self.public_key))
            key.verify(base64.b64decode(signature), timestamp.encode() + b"|" + request.body)
        except (InvalidSignature, ValueError, binascii.Error):
            return False
        return True

    def parse_event(self, request: WebhookRequest) -> CallEvent:
        data = request.json().get("data") or {}
        kind = str(data.get("event_type") or "")
        payload = data.get("payload") or {}
        if not isinstance(payload, dict):
            raise TelephonyError("Telnyx event has no payload")
        status: CallStatus | None = None
        incoming = False
        if kind == "call.initiated":
            incoming = payload.get("direction") == "incoming"
            status = CallStatus.RINGING
        elif kind == "call.answered":
            status = CallStatus.IN_PROGRESS
        elif kind == "call.hangup":
            cause = str(payload.get("hangup_cause") or "")
            status = HANGUP_CAUSES.get(cause, CallStatus.FAILED)
        answered_by: str | None = None
        if kind == "call.machine.detection.ended":
            result = str(payload.get("result") or "")
            answered_by = result if result in ("human", "machine") else None
        client_state: str | None = None
        if payload.get("client_state"):
            try:
                client_state = base64.b64decode(str(payload["client_state"])).decode()
            except (binascii.Error, UnicodeDecodeError):
                client_state = None
        return CallEvent(
            call_id=payload.get("call_control_id") or None,
            from_number=payload.get("from") or None,
            to_number=payload.get("to") or None,
            status=status,
            duration_seconds=_duration(payload) if kind == "call.hangup" else None,
            incoming=incoming,
            error=(
                str(payload.get("hangup_cause"))
                if status is CallStatus.FAILED and payload.get("hangup_cause")
                else None
            ),
            answered_by=answered_by,
            client_state=client_state if kind == "call.speak.ended" else None,
        )

    async def connect(self, event: CallEvent, media_url: str) -> WebhookReply:
        if not event.call_id:
            raise TelephonyError("Telnyx event has no call id")
        await self._post(
            "/calls/" + event.call_id + "/actions/answer", {"stream_url": media_url, **STREAM}
        )
        return WebhookReply()

    async def reject(self, event: CallEvent, message: str) -> WebhookReply:
        if event.call_id:
            await self._post("/calls/" + event.call_id + "/actions/reject", {"cause": "USER_BUSY"})
        return WebhookReply()

    async def place_call(
        self, to: str, from_: str, urls: CallUrls, *, detect_machine: bool = False
    ) -> str:
        body: dict[str, Any] = {
            "connection_id": self.connection_id,
            "to": to,
            "from": from_,
            "webhook_url": urls.events,
            "stream_url": urls.media,
            "timeout_secs": 30,
            **STREAM,
        }
        if detect_machine:
            body["answering_machine_detection"] = "detect_beep"
        data = await self._post("/calls", body)
        call_id = (data.get("data") or {}).get("call_control_id")
        if not isinstance(call_id, str) or not call_id:
            raise ProviderError(ProviderErrorKind.PROTOCOL, "Telnyx did not return a call id")
        return call_id

    async def transfer(self, call_id: str, to: str, caller_id: str) -> None:
        await self._post("/calls/" + call_id + "/actions/transfer", {"to": to, "from": caller_id})

    async def leave_message(self, call_id: str, message: str) -> None:
        # The call is hung up when Telnyx reports call.speak.ended with this state.
        state = base64.b64encode(HANGUP_AFTER_SPEAK.encode()).decode()
        await self._post(
            "/calls/" + call_id + "/actions/speak",
            {"payload": message, "voice": "female", "language": "en-US", "client_state": state},
        )

    async def hang_up(self, call_id: str) -> None:
        try:
            await self._post("/calls/" + call_id + "/actions/hangup", {})
        except ProviderError as exc:
            if exc.status not in (404, 422):  # 422: the call already ended
                raise

    async def accept_stream(self, websocket: WebSocket) -> MediaStream:
        start = await read_json_until(websocket, "start")
        info = start.get("start") or {}
        stream_id = start.get("stream_id") or info.get("stream_id")
        if not isinstance(stream_id, str) or not stream_id:
            raise TelephonyError("Telnyx stream did not report a stream id")
        media = info.get("media_format") or {}
        encoding = str(media.get("encoding") or "PCMU").upper()
        if encoding not in ("PCMU", "PCMA"):
            raise TelephonyError("Unsupported Telnyx audio encoding: " + encoding)
        serializer = TelnyxFrameSerializer(
            stream_id,
            outbound_encoding=encoding,
            inbound_encoding="PCMU",
            call_control_id=info.get("call_control_id"),
            params=TelnyxFrameSerializer.InputParams(auto_hang_up=False),
        )
        return MediaStream(serializer, info.get("call_control_id"))
