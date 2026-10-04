"""OpenAI audio transcription API; also Whisper-compatible servers
(faster-whisper-server/speaches, whisper.cpp server, LocalAI, ...)."""

from __future__ import annotations

import mimetypes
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
from app.providers.llm.openai import OPENAI_BASE_URL, bearer

OPENAI_DEFAULT_MODEL = "gpt-4o-mini-transcribe"


def _filename(content_type: str) -> str:
    extension = mimetypes.guess_extension(content_type.split(";")[0].strip()) or ".wav"
    return "audio" + extension


class OpenAICompatibleSTT(STTProvider):
    def __init__(
        self,
        http: ProviderHttp,
        api_key: str | None,
        base_url: str = OPENAI_BASE_URL,
        *,
        default_model: str = OPENAI_DEFAULT_MODEL,
        official: bool = True,
    ) -> None:
        self.http = http
        self.base_url = base_url.rstrip("/")
        self.headers = bearer(api_key)
        self.default_model = default_model
        self.official = official

    def _supports_verbose(self, model: str) -> bool:
        # OpenAI's gpt-4o transcription models only return plain json.
        return not self.official or model.startswith("whisper")

    async def transcribe(self, request: TranscriptionRequest) -> Transcript:
        model = request.model or self.default_model
        verbose = self._supports_verbose(model)
        form: dict[str, Any] = {
            "model": model,
            "response_format": "verbose_json" if verbose else "json",
        }
        if verbose:
            form["timestamp_granularities[]"] = "word"
        if request.language:
            form["language"] = request.language
        files = {"file": (_filename(request.content_type), request.audio, request.content_type)}
        body = await self.http.json(
            "POST",
            f"{self.base_url}/audio/transcriptions",
            data=form,
            files=files,
            headers=self.headers,
        )
        if not isinstance(body, dict) or "text" not in body:
            raise ProviderError(ProviderErrorKind.PROTOCOL, "Unexpected transcription response")
        words = [
            Word(str(w.get("word", "")), float(w["start"]), float(w["end"]))
            for w in body.get("words") or []
            if "start" in w and "end" in w
        ]
        return Transcript(
            text=str(body["text"]).strip(),
            language=body.get("language") or request.language,
            duration_seconds=body.get("duration"),
            words=words,
        )

    async def verify(self) -> None:
        await self.list_models()

    async def list_models(self) -> list[ModelInfo]:
        body = await self.http.json("GET", f"{self.base_url}/models", headers=self.headers)
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, list):
            raise ProviderError(ProviderErrorKind.PROTOCOL, "Unexpected models response")
        ids = sorted(str(m["id"]) for m in data if isinstance(m, dict) and "id" in m)
        if self.official:
            ids = [i for i in ids if "whisper" in i or "transcribe" in i]
        return [ModelInfo(i) for i in ids]
