from __future__ import annotations

import os
from types import TracebackType

import httpx

from projectvoice._operations import AsyncOperations, SyncOperations

DEFAULT_BASE_URL = "http://localhost:8000"
DEFAULT_TIMEOUT = httpx.Timeout(60.0, connect=10.0)


def _settings(api_key: str | None, base_url: str | None) -> tuple[str, str]:
    return (
        api_key or os.environ.get("PROJECT_VOICE_API_KEY", ""),
        base_url or os.environ.get("PROJECT_VOICE_BASE_URL", DEFAULT_BASE_URL),
    )


class ProjectVoice(SyncOperations):
    """Synchronous client.

    >>> pv = ProjectVoice(api_key="pv_live_...", base_url="https://voice.example.com/api")
    >>> calls = pv.list_calls(limit=10)

    `base_url` is the API root: `https://<your domain>/api` behind the bundled
    proxy, or `http://localhost:8000` for a development API. API keys belong to
    one workspace, so no workspace header is needed.
    """

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout: float | httpx.Timeout = DEFAULT_TIMEOUT,
        max_retries: int = 2,
        http_client: httpx.Client | None = None,
        workspace_id: str | None = None,
    ) -> None:
        key, url = _settings(api_key, base_url)
        super().__init__(
            api_key=key, base_url=url, workspace_id=workspace_id, max_retries=max_retries
        )
        self._own_client = http_client is None
        self._http = http_client or httpx.Client(timeout=timeout, follow_redirects=False)

    def close(self) -> None:
        if self._own_client:
            self._http.close()

    def __enter__(self) -> ProjectVoice:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()


class AsyncProjectVoice(AsyncOperations):
    """Asynchronous client (same methods as `ProjectVoice`, awaited)."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout: float | httpx.Timeout = DEFAULT_TIMEOUT,
        max_retries: int = 2,
        http_client: httpx.AsyncClient | None = None,
        workspace_id: str | None = None,
    ) -> None:
        key, url = _settings(api_key, base_url)
        super().__init__(
            api_key=key, base_url=url, workspace_id=workspace_id, max_retries=max_retries
        )
        self._own_client = http_client is None
        self._http = http_client or httpx.AsyncClient(timeout=timeout, follow_redirects=False)

    async def aclose(self) -> None:
        if self._own_client:
            await self._http.aclose()

    async def __aenter__(self) -> AsyncProjectVoice:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()
