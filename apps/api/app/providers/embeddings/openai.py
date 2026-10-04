"""OpenAI embeddings, also used for OpenAI-compatible servers (Ollama, vLLM, LM Studio...)."""

from __future__ import annotations

from typing import Any

from app.providers.errors import ProviderError, ProviderErrorKind
from app.providers.http import ProviderHttp
from app.providers.interfaces import EmbeddingProvider, EmbeddingRequest
from app.providers.llm.openai import OPENAI_BASE_URL, bearer


class OpenAIEmbeddings(EmbeddingProvider):
    def __init__(
        self,
        http: ProviderHttp,
        api_key: str | None,
        base_url: str = OPENAI_BASE_URL,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.http = http
        self.base_url = base_url.rstrip("/")
        self.headers = {**bearer(api_key), **(extra_headers or {})}

    async def embed(self, request: EmbeddingRequest) -> list[list[float]]:
        body: dict[str, Any] = {"model": request.model, "input": request.texts}
        data = await self.http.json(
            "POST", self.base_url + "/embeddings", json=body, headers=self.headers
        )
        items = data.get("data") if isinstance(data, dict) else None
        if not isinstance(items, list) or len(items) != len(request.texts):
            raise ProviderError(ProviderErrorKind.PROTOCOL, "Unexpected embeddings response")
        ordered = sorted(items, key=lambda item: int(item.get("index", 0)))
        vectors = [item.get("embedding") for item in ordered]
        if not all(isinstance(v, list) and v for v in vectors):
            raise ProviderError(ProviderErrorKind.PROTOCOL, "Embeddings response had no vectors")
        return [[float(x) for x in v] for v in vectors]
