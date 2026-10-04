"""The provider-neutral telephony interface.

A telephony provider (Twilio, Telnyx, Vonage) does four things for the platform:

* verifies and parses its webhooks (incoming calls, call status changes),
* tells the provider to stream call audio to our media WebSocket,
* places and hangs up calls through its REST API,
* speaks its media-stream protocol (handshake + a pipecat frame serializer).

Webhook URLs (all under the public API URL):
  /v1/telephony/accounts/{credential_id}/inbound   incoming calls (number or app setting)
  /v1/telephony/accounts/{credential_id}/events    account-level call events
  /v1/telephony/calls/{call_id}/answer             an outbound call was answered
  /v1/telephony/calls/{call_id}/events             status of one outbound call
  /v1/telephony/media/{token}                      the media WebSocket (single-use token)
"""

from __future__ import annotations

import abc
import enum
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl

from fastapi import WebSocket
from pipecat.serializers.base_serializer import FrameSerializer


class CallStatus(enum.StrEnum):
    QUEUED = "queued"
    RINGING = "ringing"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    BUSY = "busy"
    NO_ANSWER = "no_answer"
    FAILED = "failed"
    CANCELED = "canceled"

    @property
    def final(self) -> bool:
        return self in FINAL_STATUSES


FINAL_STATUSES = frozenset(
    {
        CallStatus.COMPLETED,
        CallStatus.BUSY,
        CallStatus.NO_ANSWER,
        CallStatus.FAILED,
        CallStatus.CANCELED,
    }
)


class TelephonyError(Exception):
    """A provider rejected a request or a webhook could not be understood."""


@dataclass(frozen=True, slots=True)
class WebhookRequest:
    """A provider webhook as received (before verification)."""

    url: str  # the public URL the provider called, used for signatures
    method: str
    headers: Mapping[str, str]  # lower-case names
    body: bytes
    query: Mapping[str, str] = field(default_factory=dict)

    def form(self) -> dict[str, str]:
        """Form fields (POST) or query parameters (GET)."""
        if self.method == "GET":
            return dict(self.query)
        return dict(parse_qsl(self.body.decode("utf-8", "replace"), keep_blank_values=True))

    def json(self) -> dict[str, Any]:
        if self.method == "GET" or not self.body:
            return dict(self.query)
        try:
            data = json.loads(self.body)
        except ValueError as exc:
            raise TelephonyError("Webhook body is not JSON") from exc
        if not isinstance(data, dict):
            raise TelephonyError("Webhook body is not a JSON object")
        return data


@dataclass(frozen=True, slots=True)
class CallEvent:
    """What a webhook says about a call, in platform terms."""

    call_id: str | None  # the provider's call id
    from_number: str | None = None
    to_number: str | None = None
    status: CallStatus | None = None
    duration_seconds: int | None = None
    incoming: bool = False  # a new incoming call that needs answering
    error: str | None = None
    # Answering-machine detection result: "human" or "machine".
    answered_by: str | None = None
    # Our own marker echoed by the provider (Telnyx client_state), e.g. HANGUP_AFTER_SPEAK.
    client_state: str | None = None


HANGUP_AFTER_SPEAK = "pv:hangup"


@dataclass(frozen=True, slots=True)
class WebhookReply:
    """The HTTP response to a webhook."""

    body: str = ""
    content_type: str = "text/plain"


@dataclass(frozen=True, slots=True)
class OwnedNumber:
    number: str  # E.164
    provider_ref: str | None
    label: str = ""


@dataclass(frozen=True, slots=True)
class MediaStream:
    """A connected call media stream, ready to hand to the voice pipeline."""

    serializer: FrameSerializer
    call_id: str | None  # provider call id, when the stream reports it
    audio_packet_bytes: int | None = None  # fixed outgoing packet size, if required


@dataclass(frozen=True, slots=True)
class CallUrls:
    """Webhook and media URLs for one call (all public)."""

    answer: str
    events: str
    media: str  # wss:// URL including the single-use token


class TelephonyProvider(abc.ABC):
    slug: str
    name: str

    @abc.abstractmethod
    async def verify(self) -> None:
        """Checks the account credentials (raises ProviderError)."""

    async def list_numbers(self) -> list[OwnedNumber]:
        """Numbers on the account, for import. Empty when the API cannot list them."""
        return []

    async def configure_number(
        self, number: OwnedNumber, inbound_url: str, events_url: str
    ) -> bool:
        """Points the number's incoming-call webhook at the platform. Returns False
        when the provider configures this per application, not per number."""
        return False

    @abc.abstractmethod
    def check_signature(self, request: WebhookRequest) -> bool:
        """True when the webhook really comes from the provider account."""

    @abc.abstractmethod
    def parse_event(self, request: WebhookRequest) -> CallEvent:
        """Reads a call webhook (incoming call or status change)."""

    @abc.abstractmethod
    async def connect(self, event: CallEvent, media_url: str) -> WebhookReply:
        """Answers a call and streams its audio to `media_url`. Some providers
        reply with call instructions, others answer through their REST API."""

    @abc.abstractmethod
    async def reject(self, event: CallEvent, message: str) -> WebhookReply:
        """Declines a call (speaking `message` where the provider can)."""

    @abc.abstractmethod
    async def place_call(
        self, to: str, from_: str, urls: CallUrls, *, detect_machine: bool = False
    ) -> str:
        """Dials a number; returns the provider call id. With `detect_machine` the
        provider reports (in a status webhook) whether a person or a machine answered."""

    async def transfer(self, call_id: str, to: str, caller_id: str) -> None:
        """Moves a live call to another number (the AI leaves the call)."""
        raise TelephonyError(self.name + " cannot transfer calls")

    async def leave_message(self, call_id: str, message: str) -> None:
        """Speaks `message` with the provider's voice, then ends the call."""
        raise TelephonyError(self.name + " cannot leave messages")

    @abc.abstractmethod
    async def hang_up(self, call_id: str) -> None:
        """Ends a call (no error if it already ended)."""

    @abc.abstractmethod
    async def accept_stream(self, websocket: WebSocket) -> MediaStream:
        """Reads the media-stream handshake and returns the serializer for it."""


def xml_escape(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


async def read_json_until(websocket: WebSocket, event_name: str, limit: int = 5) -> dict[str, Any]:
    """Reads JSON text messages until one has `event == event_name`."""
    for _ in range(limit):
        raw = await websocket.receive_text()
        try:
            message = json.loads(raw)
        except ValueError as exc:
            raise TelephonyError("Media stream sent invalid JSON") from exc
        if isinstance(message, dict) and message.get("event") == event_name:
            return message
    raise TelephonyError("Media stream did not start")
