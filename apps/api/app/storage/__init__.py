"""Where call recordings are kept: a local folder (default) or S3-compatible storage.

Stored references are a file path (local) or `s3://bucket/key`, so recordings
made before switching stores stay downloadable.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import httpx

from app.core.config import Settings
from app.core.logging import get_logger
from app.storage.s3 import S3Client, S3Error

log = get_logger(__name__)

CHUNK = 64 * 1024


class RecordingNotFoundError(Exception):
    pass


class RecordingStore:
    def __init__(self, settings: Settings, http: httpx.AsyncClient | None = None) -> None:
        self.local_root = Path(settings.recordings_dir)
        self.s3: S3Client | None = None
        if settings.recordings_storage == "s3":
            self.s3 = S3Client(
                endpoint=settings.s3_endpoint or "",
                bucket=settings.s3_bucket or "",
                region=settings.s3_region,
                access_key=settings.s3_access_key_id or "",
                secret_key=(
                    settings.s3_secret_access_key.get_secret_value()
                    if settings.s3_secret_access_key
                    else ""
                ),
                http=http or httpx.AsyncClient(),
                path_style=settings.s3_path_style,
            )
        self.prefix = settings.s3_prefix.strip("/")

    async def prepare(self) -> None:
        """Creates the S3 bucket when missing (best effort: logged, never fatal)."""
        if self.s3 is None:
            return
        try:
            if await self.s3.ensure_bucket():
                log.info("recordings_bucket_created", bucket=self.s3.bucket)
        except S3Error as exc:
            log.warning("recordings_bucket_unavailable", bucket=self.s3.bucket, error=str(exc))

    async def aclose(self) -> None:
        if self.s3 is not None:
            await self.s3.http.aclose()

    def _key(self, workspace_id: uuid.UUID, conversation_id: uuid.UUID) -> str:
        name = f"{workspace_id}/{conversation_id}.wav"
        return f"{self.prefix}/{name}" if self.prefix else name

    async def save(self, workspace_id: uuid.UUID, conversation_id: uuid.UUID, wav: bytes) -> str:
        """Stores the WAV and returns the reference kept on the conversation."""
        if self.s3 is not None:
            key = self._key(workspace_id, conversation_id)
            await self.s3.put(key, wav, "audio/wav")
            return f"s3://{self.s3.bucket}/{key}"
        folder = self.local_root / str(workspace_id)
        target = folder / f"{conversation_id}.wav"
        await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(target.write_bytes, wav)
        return str(target)

    def _s3_object(self, ref: str) -> tuple[S3Client, str]:
        bucket, _, key = ref.removeprefix("s3://").partition("/")
        if self.s3 is None or bucket != self.s3.bucket or not key:
            raise RecordingNotFoundError("The recording is in storage that is not configured")
        return self.s3, key

    def _local(self, ref: str) -> Path:
        root = self.local_root.resolve()
        path = Path(ref).resolve()
        if root not in path.parents or not path.is_file():
            raise RecordingNotFoundError("Recording not found")
        return path

    async def open(self, ref: str) -> AsyncIterator[bytes]:
        """The recording's bytes, streamed. Raises RecordingNotFoundError."""
        if ref.startswith("s3://"):
            s3, key = self._s3_object(ref)
            if not await s3.exists(key):
                raise RecordingNotFoundError("Recording not found")
            return s3.stream(key)
        path = await asyncio.to_thread(self._local, ref)
        return _read_file(path)

    async def delete(self, ref: str) -> None:
        try:
            if ref.startswith("s3://"):
                s3, key = self._s3_object(ref)
                await s3.delete(key)
                return
            path = await asyncio.to_thread(self._local, ref)
        except RecordingNotFoundError:
            return
        await asyncio.to_thread(path.unlink, missing_ok=True)


async def _read_file(path: Path) -> AsyncIterator[bytes]:
    handle = await asyncio.to_thread(path.open, "rb")
    try:
        while chunk := await asyncio.to_thread(handle.read, CHUNK):
            yield chunk
    finally:
        await asyncio.to_thread(handle.close)


__all__ = ["RecordingNotFoundError", "RecordingStore", "S3Error"]
