"""Deepgram pre-recorded transcription (streaming STT arrives with real-time voice)."""

from __future__ import annotations

from typing import Any

from app.providers.errors import ProviderError, ProviderErrorKind
from app.providers.http import ProviderHttp
from app.providers.interfaces import (
    ModelInfo,
    STTProvider,
    Transcript,
    TranscriptionRequest,
    Word,
)

DEEPGRAM_BASE_URL = "https://api.deepgram.com/v1"
DEFAULT_MODEL = "nova-3"


class DeepgramSTT(STTProvider):
    def __init__(self, http: ProviderHttp, api_key: str) -> None:
        self.http = http
        self.headers = {"authorization": f"Token {api_key}"}

    async def transcribe(self, request: TranscriptionRequest) -> Transcript:
        params: dict[str, str] = {
            "model": request.model or DEFAULT_MODEL,
            "smart_format": "true",
            "punctuate": "true",
        }
        if request.language:
            params["language"] = request.language
        else:
            params["detect_language"] = "true"
        body = await self.http.json(
            "POST",
            f"{DEEPGRAM_BASE_URL}/listen",
            params=params,
            content=request.audio,
            headers={**self.headers, "content-type": request.content_type},
        )
        try:
            channel: dict[str, Any] = body["results"]["channels"][0]
            alternative: dict[str, Any] = channel["alternatives"][0]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(
                ProviderErrorKind.PROTOCOL, "Unexpected transcription response"
            ) from exc
        words = [
            Word(
                str(w.get("punctuated_word") or w.get("word", "")),
                float(w["start"]),
                float(w["end"]),
            )
            for w in alternative.get("words") or []
            if "start" in w and "end" in w
        ]
        return Transcript(
            text=str(alternative.get("transcript", "")),
            language=channel.get("detected_language") or request.language,
            duration_seconds=(body.get("metadata") or {}).get("duration"),
            confidence=alternative.get("confidence"),
            words=words,
        )

    async def verify(self) -> None:
        await self.http.json("GET", f"{DEEPGRAM_BASE_URL}/projects", headers=self.headers)

    async def list_models(self) -> list[ModelInfo]:
        body = await self.http.json("GET", f"{DEEPGRAM_BASE_URL}/models", headers=self.headers)
        names = {
            str(m.get("canonical_name") or m.get("name"))
            for m in (body.get("stt") or [])
            if m.get("canonical_name") or m.get("name")
        }
        return [ModelInfo(n) for n in sorted(names)]
