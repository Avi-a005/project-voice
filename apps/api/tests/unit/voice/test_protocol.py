import json

from pipecat.frames.frames import (
    InputAudioRawFrame,
    InputTransportMessageFrame,
    InterruptionFrame,
    OutputAudioRawFrame,
    TextFrame,
)

from app.voice.protocol import VoiceSerializer, event


async def test_audio_in_and_out() -> None:
    s = VoiceSerializer()
    frame = await s.deserialize(b"\x01\x00\x02\x00")
    assert isinstance(frame, InputAudioRawFrame)
    assert frame.sample_rate == 16000
    assert await s.deserialize(b"\x01\x00\x02") is None  # odd byte count
    out = OutputAudioRawFrame(audio=b"\x05\x00", sample_rate=24000, num_channels=1)
    assert await s.serialize(out) == b"\x05\x00"


async def test_events_and_interruptions() -> None:
    s = VoiceSerializer()
    assert json.loads(await s.serialize(InterruptionFrame())) == {"type": "interrupt"}  # type: ignore[arg-type]
    payload = await s.serialize(event("transcript", {"role": "user", "text": "hi"}))
    assert json.loads(payload) == {"role": "user", "text": "hi", "type": "transcript"}  # type: ignore[arg-type]
    assert await s.serialize(TextFrame(text="not sent")) is None


async def test_client_messages_are_validated() -> None:
    s = VoiceSerializer()
    frame = await s.deserialize('{"type": "end"}')
    assert isinstance(frame, InputTransportMessageFrame)
    assert frame.message == {"type": "end"}
    for bad in ["not json", "[1, 2]", '{"no_type": 1}', "x" * 5000]:
        assert await s.deserialize(bad) is None
