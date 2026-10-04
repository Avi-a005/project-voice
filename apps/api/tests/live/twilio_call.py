"""A real phone call against a running API, with this script playing Twilio.

It does what Twilio does on an incoming call: posts a signed webhook to the
number's Voice URL, opens the media stream from the TwiML reply and streams
caller audio as 8 kHz mu-law in 20 ms packets (silence between sentences, like
a real phone line). The caller's sentences are spoken by Kokoro. Everything
else is the real stack: local Whisper, Ollama and Kokoro behind the platform.

    TELEPHONY_PUBLIC_URL=https://voice.example.com/api uv run uvicorn app.main:app
    uv run python -m tests.live.twilio_call
    uv run python -m tests.live.twilio_call --scenario keypad     # digits on the keypad
    uv run python -m tests.live.twilio_call --scenario transfer   # asks for a person

Prints the conversation and per-turn latency (end of caller speech to the first
agent audio packet on the phone line), and saves the call audio to a WAV file.
"""

from __future__ import annotations

import argparse
import asyncio
import audioop
import base64
import json
import os
import tempfile
import time
import uuid
import wave
from typing import Any

import httpx
import websockets

from app.telephony.twilio import twilio_signature

API = "http://127.0.0.1:8000"
ORIGIN = "http://localhost:3000"
SID = "AC" + "0" * 32
TOKEN = "local-simulated-twilio-auth-token"
PACKET = 160  # 20 ms of 8 kHz mu-law
SILENCE = b"\xff" * PACKET
# What the caller does: say a sentence, or press keys ("keys:4711#").
SCENARIOS = {
    "booking": [
        "Hi, I would like to book a haircut for Monday morning, please.",
        "Ten o'clock works. My name is Ravi.",
    ],
    "keypad": [
        "Hi, I want to check my booking. I will type my booking number on the keypad.",
        "keys:4711#",
    ],
    "transfer": ["Hi. Can I please speak to a real person?"],
}
TRANSFER_TO = "+14155550123"


async def caller_audio(http: httpx.AsyncClient, text: str) -> bytes:
    """Kokoro speech (24 kHz PCM) converted to 8 kHz mu-law."""
    response = await http.post(
        "http://127.0.0.1:8880/v1/audio/speech",
        json={"model": "kokoro", "input": text, "voice": "am_michael", "response_format": "pcm"},
        timeout=60,
    )
    response.raise_for_status()
    pcm8k, _ = audioop.ratecv(response.content, 2, 1, 24_000, 8_000, None)
    return audioop.lin2ulaw(pcm8k, 2)


async def setup(http: httpx.AsyncClient, model: str, scenario: str) -> dict[str, str]:
    me = (
        await http.post(
            "/v1/auth/register",
            json={
                "email": "phone-" + uuid.uuid4().hex[:8] + "@example.com",
                "password": "a-very-long-password",
                "display_name": "Phone Tester",
            },
        )
    ).json()
    http.headers["x-workspace-id"] = me["workspaces"][0]["id"]

    async def cred(provider: str, values: dict[str, str]) -> str:
        body = {"provider": provider, "label": provider, "values": values}
        response = await http.post("/v1/credentials", json=body)
        response.raise_for_status()
        return str(response.json()["id"])

    llm = await cred("openai_compatible", {"base_url": "http://127.0.0.1:11434/v1"})
    stt = await cred(
        "whisper_compatible",
        {"base_url": "http://127.0.0.1:8001/v1", "model": "Systran/faster-whisper-base.en"},
    )
    tts = await cred(
        "openai_compatible_tts", {"base_url": "http://127.0.0.1:8880/v1", "model": "kokoro"}
    )
    phone = await cred("twilio", {"account_sid": SID, "auth_token": TOKEN})
    agent = (await http.post("/v1/agents", json={"name": "Ava", "template": "booking"})).json()
    config = agent["config"]
    config["llm"] = {"credential_id": llm, "model": model}
    config["voice"] = {"credential_id": tts, "voice_id": "af_heart"}
    config["stt"] = {"credential_id": stt}
    config["variables"][0]["default"] = "Glow Hair Salon"
    if scenario == "transfer":
        config["phone"] = {"transfer_number": TRANSFER_TO}
    (await http.patch("/v1/agents/" + agent["id"], json={"config": config})).raise_for_status()
    number = await http.post(
        "/v1/phone-numbers",
        json={"credential_id": phone, "number": "+14155550100", "inbound_agent_id": agent["id"]},
    )
    number.raise_for_status()
    return {"agent": agent["id"], "inbound_url": number.json()["inbound_url"]}


async def incoming_call(http: httpx.AsyncClient, inbound_url: str) -> tuple[str, str]:
    """Posts the signed incoming-call webhook; returns the media stream URL."""
    params = {
        "AccountSid": SID,
        "CallSid": "CA" + uuid.uuid4().hex,
        "From": "+14155550199",
        "To": "+14155550100",
        "CallStatus": "ringing",
        "Direction": "inbound",
    }
    path = "/v1/telephony" + inbound_url.split("/v1/telephony", 1)[1]
    signature = twilio_signature(TOKEN, inbound_url, params)
    reply = await http.post(path, data=params, headers={"x-twilio-signature": signature})
    reply.raise_for_status()
    stream = reply.text.split('<Stream url="', 1)[1].split('"', 1)[0]
    # The public wss:// URL points at the proxy; connect to the local API directly.
    return "ws://127.0.0.1:8000/v1/telephony" + stream.split("/v1/telephony", 1)[1], params[
        "CallSid"
    ]


async def run(model: str, scenario: str) -> None:
    caller = SCENARIOS[scenario]
    async with httpx.AsyncClient(base_url=API, headers={"origin": ORIGIN}, timeout=30) as http:
        ids = await setup(http, model, scenario)
        sentences = [
            b"" if text.startswith("keys:") else await caller_audio(http, text) for text in caller
        ]
        media_url, call_sid = await incoming_call(http, ids["inbound_url"])

        agent_audio = bytearray()
        caller_track = bytearray()
        last_agent_packet = 0.0
        first_packet_after: list[float] = []
        speech_ended_at: float | None = None
        clears = 0

        async with websockets.connect(media_url) as ws:
            stream_sid = "MZ" + uuid.uuid4().hex
            await ws.send(
                json.dumps({"event": "connected", "protocol": "Call", "version": "1.0.0"})
            )
            await ws.send(
                json.dumps(
                    {
                        "event": "start",
                        "sequenceNumber": "1",
                        "streamSid": stream_sid,
                        "start": {
                            "streamSid": stream_sid,
                            "accountSid": SID,
                            "callSid": call_sid,
                            "tracks": ["inbound"],
                            "customParameters": {},
                            "mediaFormat": {
                                "encoding": "audio/x-mulaw",
                                "sampleRate": 8000,
                                "channels": 1,
                            },
                        },
                    }
                )
            )
            queue: list[bytes] = []
            started = time.perf_counter()

            async def send_line() -> None:
                nonlocal speech_ended_at
                sequence = 1
                next_at = time.perf_counter()
                while True:
                    packet = queue.pop(0) if queue else SILENCE
                    if packet is SPEECH_END:
                        speech_ended_at = time.perf_counter()
                        packet = SILENCE
                    caller_track.extend(packet)
                    sequence += 1
                    await ws.send(
                        json.dumps(
                            {
                                "event": "media",
                                "sequenceNumber": str(sequence),
                                "streamSid": stream_sid,
                                "media": {"payload": base64.b64encode(packet).decode()},
                            }
                        )
                    )
                    next_at += 0.02
                    await asyncio.sleep(max(0.0, next_at - time.perf_counter()))

            async def receive() -> None:
                nonlocal last_agent_packet, speech_ended_at, clears
                async for raw in ws:
                    message = json.loads(raw)
                    if message.get("event") == "media":
                        assert message["streamSid"] == stream_sid
                        now = time.perf_counter()
                        if speech_ended_at is not None:
                            first_packet_after.append(now - speech_ended_at)
                            speech_ended_at = None
                        agent_audio.extend(base64.b64decode(message["media"]["payload"]))
                        last_agent_packet = now
                    elif message.get("event") == "clear":
                        clears += 1

            async def agent_done(limit: float) -> None:
                """Waits until the agent has spoken and then been quiet for 1.2 s.
                Agent audio arrives faster than real time, so allow for playback."""
                deadline = time.perf_counter() + limit
                while time.perf_counter() < deadline:
                    await asyncio.sleep(0.1)
                    played = len(agent_audio) / 8000  # seconds of audio received
                    elapsed = time.perf_counter() - started
                    if (
                        last_agent_packet
                        and time.perf_counter() - last_agent_packet > 1.2
                        and elapsed >= played
                    ):
                        return
                raise TimeoutError("The agent did not answer in time")

            sender = asyncio.create_task(send_line())
            receiver = asyncio.create_task(receive())
            await agent_done(60)  # greeting
            print(f"greeting heard after {last_agent_packet - started:.2f}s of call time")
            for text, audio in zip(caller, sentences, strict=True):
                print("caller:", text)
                if text.startswith("keys:"):
                    for digit in text[5:]:
                        await ws.send(
                            json.dumps(
                                {
                                    "event": "dtmf",
                                    "streamSid": stream_sid,
                                    "dtmf": {"track": "inbound_track", "digit": digit},
                                }
                            )
                        )
                        await asyncio.sleep(0.3)
                    speech_ended_at = time.perf_counter()
                    last_agent_packet = 0.0
                    await agent_done(60)
                    continue
                for i in range(0, len(audio), PACKET):
                    queue.append(audio[i : i + PACKET].ljust(PACKET, b"\xff"))
                queue.append(SPEECH_END)
                await asyncio.sleep(len(audio) / 8000)
                last_agent_packet = 0.0
                await agent_done(60)
            await ws.send(json.dumps({"event": "stop", "streamSid": stream_sid}))
            sender.cancel()
            receiver.cancel()

        await asyncio.sleep(1.5)
        calls = (await http.get("/v1/calls")).json()
        call = calls[0]
        conversation = (await http.get("/v1/conversations/" + call["conversation_id"])).json()
        print("\ncall status:", call["status"], "| duration:", call["duration_seconds"], "s")
        print("conversation:")
        for message in conversation["messages"]:
            metrics = message.get("metrics") or {}
            timing = ""
            if message["role"] == "assistant" and metrics.get("voice_to_voice_ms"):
                timing = f"  [voice-to-voice {metrics['voice_to_voice_ms']} ms]"
            print(f"  {message['role']:>9}: {message['content']}{timing}")
        print("\nphone line: end of caller speech -> first agent audio packet:")
        for gap in first_packet_after:
            print(f"  {gap:.2f}s")
        print("interruptions (clear events):", clears)
        out = os.path.join(tempfile.gettempdir(), "pv-phone-call.wav")
        with wave.open(out, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(8000)
            wav.writeframes(audioop.ulaw2lin(bytes(agent_audio), 2))
        print("agent audio saved to", out)


SPEECH_END: Any = object()

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="qwen3:4b-instruct")
    parser.add_argument("--scenario", choices=sorted(SCENARIOS), default="booking")
    args = parser.parse_args()
    asyncio.run(run(args.model, args.scenario))
