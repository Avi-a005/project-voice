"""Vonage Voice API with WebSocket audio.

Incoming calls hit the Vonage application's answer URL and get an NCCO that
connects the call to a WebSocket (16 kHz linear PCM, 20 ms binary frames). API
requests are authenticated with a short-lived RS256 JWT signed by the
application's private key. Signed webhooks carry an HS256 JWT made with the
account's signature secret, including a SHA-256 hash of the body.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from typing import Any

import jwt
from fastapi import WebSocket
from pipecat.serializers.vonage import VonageFrameSerializer

from app.providers.errors import ProviderError, ProviderErrorKind
from app.providers.http import ProviderHttp
from app.telephony.base import (
    CallEvent,
    CallStatus,
    CallUrls,
    MediaStream,
    TelephonyProvider,
    WebhookReply,
    WebhookRequest,
    read_json_until,
)

API = "https://api.nexmo.com/v1"
NCCO = "application/json"
AUDIO_PACKET_BYTES = 640  # 20 ms of 16 kHz 16-bit mono, the size Vonage requires
STATUSES = {
    "started": CallStatus.QUEUED,
    "ringing": CallStatus.RINGING,
    "answered": CallStatus.IN_PROGRESS,
    "completed": CallStatus.COMPLETED,
    "busy": CallStatus.BUSY,
    "rejected": CallStatus.BUSY,
    "timeout": CallStatus.NO_ANSWER,
    "unanswered": CallStatus.NO_ANSWER,
    "cancelled": CallStatus.CANCELED,
    "failed": CallStatus.FAILED,
}
SIGNATURE_TOLERANCE_SECONDS = 300


def e164(number: object) -> str | None:
    """Vonage sends numbers without the leading +."""
    text = str(number or "").strip()
    if not text:
        return None
    return text if text.startswith("+") or not text.isdigit() else "+" + text


class VonageTelephony(TelephonyProvider):
    slug = "vonage"
    name = "Vonage"

    def __init__(
        self, http: ProviderHttp, application_id: str, private_key: str, signature_secret: str
    ) -> None:
        self.http = http
        self.application_id = application_id
        self.private_key = private_key
        self.signature_secret = signature_secret

    def _token(self) -> str:
        now = int(time.time())
        claims = {
            "application_id": self.application_id,
            "iat": now,
            "exp": now + 300,
            "jti": uuid.uuid4().hex,
        }
        try:
            return jwt.encode(claims, self.private_key, algorithm="RS256")
        except (ValueError, TypeError, jwt.PyJWTError) as exc:
            raise ProviderError(
                ProviderErrorKind.AUTH, "The private key is not a valid RSA key (PEM)"
            ) from exc

    @property
    def _headers(self) -> dict[str, str]:
        return {"authorization": "Bearer " + self._token()}

    async def verify(self) -> None:
        headers = self._headers  # fails early on an unusable private key
        await self.http.json("GET", API + "/calls?page_size=1", headers=headers)

    def check_signature(self, request: WebhookRequest) -> bool:
        header = request.headers.get("authorization", "")
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "bearer" or not token:
            return False
        try:
            claims = jwt.decode(
                token,
                self.signature_secret,
                algorithms=["HS256"],
                options={"require": ["iat"]},
                leeway=SIGNATURE_TOLERANCE_SECONDS,
            )
        except jwt.PyJWTError:
            return False
        if abs(time.time() - float(claims["iat"])) > SIGNATURE_TOLERANCE_SECONDS:
            return False
        if request.body:
            expected = hashlib.sha256(request.body).hexdigest()
            if not hmac.compare_digest(str(claims.get("payload_hash", "")), expected):
                return False
        return True

    def parse_event(self, request: WebhookRequest) -> CallEvent:
        body = request.json()
        raw = body.get("status")
        duration = body.get("duration")
        status = STATUSES.get(str(raw)) if raw else None
        # Advanced machine detection reports status "human" or "machine".
        answered_by = str(raw) if raw in ("human", "machine") else None
        return CallEvent(
            call_id=str(body.get("uuid") or "") or None,
            from_number=e164(body.get("from")),
            to_number=e164(body.get("to")),
            status=status,
            duration_seconds=int(str(duration)) if str(duration or "").isdigit() else None,
            # Answer webhooks have no status; event webhooks always do.
            incoming=raw is None and bool(body.get("uuid")),
            error=str(body.get("detail"))
            if status is CallStatus.FAILED and body.get("detail")
            else None,
            answered_by=answered_by,
        )

    async def connect(self, event: CallEvent, media_url: str) -> WebhookReply:
        ncco: list[dict[str, Any]] = [
            {
                "action": "connect",
                "endpoint": [
                    {
                        "type": "websocket",
                        "uri": media_url,
                        "content-type": "audio/l16;rate=16000",
                    }
                ],
            }
        ]
        return WebhookReply(json.dumps(ncco), NCCO)

    async def reject(self, event: CallEvent, message: str) -> WebhookReply:
        return WebhookReply(json.dumps([{"action": "talk", "text": message}]), NCCO)

    async def place_call(
        self, to: str, from_: str, urls: CallUrls, *, detect_machine: bool = False
    ) -> str:
        body: dict[str, Any] = {
            "to": [{"type": "phone", "number": to.lstrip("+")}],
            "from": {"type": "phone", "number": from_.lstrip("+")},
            "answer_url": [urls.answer],
            "answer_method": "POST",
            "event_url": [urls.events],
            "event_method": "POST",
            "ringing_timer": 30,
        }
        if detect_machine:
            body["advanced_machine_detection"] = {
                "behavior": "continue",
                "mode": "detect_beep",
                "beep_timeout": 45,
            }
        data = await self.http.json("POST", API + "/calls", headers=self._headers, json=body)
        call_id = data.get("uuid")
        if not isinstance(call_id, str) or not call_id:
            raise ProviderError(ProviderErrorKind.PROTOCOL, "Vonage did not return a call id")
        return call_id

    async def _transfer_to(self, call_id: str, ncco: list[dict[str, Any]]) -> None:
        await self.http.request(
            "PUT",
            API + "/calls/" + call_id,
            headers=self._headers,
            json={"action": "transfer", "destination": {"type": "ncco", "ncco": ncco}},
        )

    async def transfer(self, call_id: str, to: str, caller_id: str) -> None:
        await self._transfer_to(
            call_id,
            [
                {
                    "action": "connect",
                    "from": caller_id.lstrip("+"),
                    "endpoint": [{"type": "phone", "number": to.lstrip("+")}],
                }
            ],
        )

    async def leave_message(self, call_id: str, message: str) -> None:
        # The call ends when the NCCO finishes.
        await self._transfer_to(call_id, [{"action": "talk", "text": message}])

    async def hang_up(self, call_id: str) -> None:
        try:
            await self.http.request(
                "PUT", API + "/calls/" + call_id, headers=self._headers, json={"action": "hangup"}
            )
        except ProviderError as exc:
            if exc.status not in (400, 404):  # already ended
                raise

    async def accept_stream(self, websocket: WebSocket) -> MediaStream:
        await read_json_until(websocket, "websocket:connected")
        serializer = VonageFrameSerializer()
        return MediaStream(serializer, None, audio_packet_bytes=AUDIO_PACKET_BYTES)
