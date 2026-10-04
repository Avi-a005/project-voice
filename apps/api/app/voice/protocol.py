"""Wire protocol between the browser and a voice session (one WebSocket).

Binary messages carry raw audio, little-endian signed 16-bit mono PCM:
  * client -> server: microphone audio at ``INPUT_SAMPLE_RATE``
  * server -> client: agent speech at ``OUTPUT_SAMPLE_RATE``

Text messages carry JSON events with a ``type`` field. Server events:
  ready, user_started_speaking, user_stopped_speaking, transcript, bot_text,
  bot_started_speaking, bot_stopped_speaking, interrupt, turn_metrics, error, ended.
Client events: ``{"type": "end"}`` to hang up.

The protocol is deliberately small and independent of pipecat so the browser
client does not depend on the server framework.
"""

from __future__ import annotations

import json
from typing import Any

from pipecat.frames.frames import (
    Frame,
    InputAudioRawFrame,
    InputTransportMessageFrame,
    InterruptionFrame,
    OutputAudioRawFrame,
    OutputTransportMessageFrame,
    OutputTransportMessageUrgentFrame,
)
from pipecat.serializers.base_serializer import FrameSerializer

INPUT_SAMPLE_RATE = 16_000
OUTPUT_SAMPLE_RATE = 24_000
MAX_CLIENT_TEXT_BYTES = 4096


def event(event_type: str, data: dict[str, Any] | None = None) -> OutputTransportMessageUrgentFrame:
    """A server event for the client, as a frame the transport will send."""
    return OutputTransportMessageUrgentFrame(message={**(data or {}), "type": event_type})


class VoiceSerializer(FrameSerializer):
    def __init__(self) -> None:
        super().__init__(FrameSerializer.InputParams(ignore_rtvi_messages=True))

    async def serialize(self, frame: Frame) -> str | bytes | None:
        if isinstance(frame, OutputAudioRawFrame):
            return bytes(frame.audio)
        if isinstance(frame, InterruptionFrame):
            return json.dumps({"type": "interrupt"})
        if isinstance(frame, (OutputTransportMessageFrame, OutputTransportMessageUrgentFrame)):
            if self.should_ignore_frame(frame):
                return None
            return json.dumps(frame.message, default=str)
        return None

    async def deserialize(self, data: str | bytes) -> Frame | None:
        if isinstance(data, bytes):
            if len(data) % 2:  # PCM16 needs whole samples
                return None
            return InputAudioRawFrame(audio=data, sample_rate=INPUT_SAMPLE_RATE, num_channels=1)
        if len(data) > MAX_CLIENT_TEXT_BYTES:
            return None
        try:
            message = json.loads(data)
        except ValueError:
            return None
        if not isinstance(message, dict) or not isinstance(message.get("type"), str):
            return None
        return InputTransportMessageFrame(message=message)
