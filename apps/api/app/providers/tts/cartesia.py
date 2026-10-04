"""Cartesia text-to-speech (bytes endpoint, streamed)."""

from __future__ import annotations

from collections.abc import AsyncIterator

from app.providers.errors import ProviderError, ProviderErrorKind
from app.providers.http import ProviderHttp
from app.providers.interfaces import SpeechRequest, TTSProvider, VoiceInfo

CARTESIA_BASE_URL = "https://api.cartesia.ai"
CARTESIA_VERSION = "2026-08-14"
DEFAULT_MODEL = "sonic-3.6"
_MAX_VOICE_PAGES = 5


class CartesiaTTS(TTSProvider):
    content_type = "audio/mpeg"

    def __init__(self, http: ProviderHttp, api_key: str) -> None:
        self.http = http
        # Per the API reference (version 2026-08-14) the key is sent as the Authorization value.
        self.headers = {"authorization": api_key, "cartesia-version": CARTESIA_VERSION}

    async def synthesize(self, request: SpeechRequest) -> AsyncIterator[bytes]:
        body = {
            "model_id": request.model or DEFAULT_MODEL,
            "transcript": request.text,
            "voice": request.voice,
            "output_format": {"container": "mp3", "sample_rate": 44100, "bit_rate": 128000},
        }
        async with self.http.stream(
            "POST", f"{CARTESIA_BASE_URL}/tts/bytes", json=body, headers=self.headers
        ) as response:
            async for chunk in response.aiter_bytes():
                if chunk:
                    yield chunk

    async def list_voices(self) -> list[VoiceInfo]:
        voices: list[VoiceInfo] = []
        params: dict[str, str | int] = {"limit": 100}
        for _ in range(_MAX_VOICE_PAGES):
            body = await self.http.json(
                "GET", f"{CARTESIA_BASE_URL}/voices", headers=self.headers, params=params
            )
            data = body.get("data") if isinstance(body, dict) else None
            if not isinstance(data, list):
                raise ProviderError(ProviderErrorKind.PROTOCOL, "Unexpected voices response")
            voices.extend(
                VoiceInfo(
                    id=str(v["id"]),
                    name=str(v.get("name") or v["id"]),
                    language=v.get("language"),
                    description=v.get("description"),
                )
                for v in data
                if "id" in v
            )
            if not body.get("has_more") or not data:
                break
            params["starting_after"] = str(data[-1]["id"])
        return voices
