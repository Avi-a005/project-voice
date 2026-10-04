"""Gemini embeddings (batchEmbedContents), with query/document task types."""

from __future__ import annotations

from app.providers.errors import ProviderError, ProviderErrorKind
from app.providers.http import ProviderHttp
from app.providers.interfaces import EmbeddingProvider, EmbeddingRequest
from app.providers.llm.google import GEMINI_BASE_URL, model_path


class GoogleEmbeddings(EmbeddingProvider):
    max_batch = 100

    def __init__(self, http: ProviderHttp, api_key: str) -> None:
        self.http = http
        self.headers = {"x-goog-api-key": api_key}

    async def embed(self, request: EmbeddingRequest) -> list[list[float]]:
        task = "RETRIEVAL_QUERY" if request.purpose == "query" else "RETRIEVAL_DOCUMENT"
        path = model_path(request.model)
        body = {
            "requests": [
                {"model": path, "content": {"parts": [{"text": t}]}, "taskType": task}
                for t in request.texts
            ]
        }
        data = await self.http.json(
            "POST",
            GEMINI_BASE_URL + "/" + path + ":batchEmbedContents",
            json=body,
            headers=self.headers,
        )
        items = data.get("embeddings") if isinstance(data, dict) else None
        if not isinstance(items, list) or len(items) != len(request.texts):
            raise ProviderError(ProviderErrorKind.PROTOCOL, "Unexpected embeddings response")
        vectors = [item.get("values") for item in items]
        if not all(isinstance(v, list) and v for v in vectors):
            raise ProviderError(ProviderErrorKind.PROTOCOL, "Embeddings response had no vectors")
        return [[float(x) for x in v] for v in vectors]
