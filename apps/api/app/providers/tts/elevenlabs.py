"""ElevenLabs text-to-speech (streaming)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from urllib.parse import quote

from app.providers.errors import ProviderError, ProviderErrorKind
from app.providers.http import ProviderHttp
from app.providers.interfaces import SpeechRequest, TTSProvider, VoiceInfo

ELEVENLABS_BASE_URL = "https://api.elevenlabs.io"
DEFAULT_MODEL = "eleven_multilingual_v2"
OUTPUT_FORMAT = "mp3_44100_128"
_MAX_VOICE_PAGES = 5


class ElevenLabsTTS(TTSProvider):
    content_type = "audio/mpeg"

    def __init__(self, http: ProviderHttp, api_key: str) -> None:
        self.http = http
        self.headers = {"xi-api-key": api_key}

    async def synthesize(self, request: SpeechRequest) -> AsyncIterator[bytes]:
        url = f"{ELEVENLABS_BASE_URL}/v1/text-to-speech/{quote(request.voice, safe='')}/stream"
        body = {"text": request.text, "model_id": request.model or DEFAULT_MODEL}
        async with self.http.stream(
            "POST", url, params={"output_format": OUTPUT_FORMAT}, json=body, headers=self.headers
        ) as response:
            async for chunk in response.aiter_bytes():
                if chunk:
                    yield chunk

    async def list_voices(self) -> list[VoiceInfo]:
        voices: list[VoiceInfo] = []
        params: dict[str, str | int] = {"page_size": 100}
        for _ in range(_MAX_VOICE_PAGES):
            body = await self.http.json(
                "GET", f"{ELEVENLABS_BASE_URL}/v2/voices", headers=self.headers, params=params
            )
            data = body.get("voices") if isinstance(body, dict) else None
            if not isinstance(data, list):
                raise ProviderError(ProviderErrorKind.PROTOCOL, "Unexpected voices response")
            for v in data:
                if "voice_id" in v:
                    labels = v.get("labels") or {}
                    voices.append(
                        VoiceInfo(
                            id=str(v["voice_id"]),
                            name=str(v.get("name") or v["voice_id"]),
                            language=labels.get("language"),
                            description=v.get("description") or labels.get("description"),
                        )
                    )
            if not body.get("has_more") or not body.get("next_page_token"):
                break
            params["next_page_token"] = body["next_page_token"]
        return voices
