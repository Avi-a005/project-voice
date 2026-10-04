"""`Idempotency-Key` support for requests that must not run twice.

A client that retries a request (for example after a timeout) sends the same
`Idempotency-Key` header; the platform then returns the result of the first
request instead of doing the work again (placing a second phone call). Keys
are scoped to the workspace and the operation and remembered for 24 hours.
Only a digest of the key is stored.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Awaitable, Callable
from typing import TypeVar

from fastapi import Request
from redis.asyncio import Redis

from app.core.errors import ConflictError, UnprocessableError

T = TypeVar("T")
TTL_SECONDS = 24 * 3600
IN_PROGRESS = "pending"
MAX_KEY_LENGTH = 255


async def run_once(
    request: Request,
    workspace_id: uuid.UUID,
    operation: str,
    create: Callable[[], Awaitable[T]],
    created_id: Callable[[T], uuid.UUID],
    load: Callable[[uuid.UUID], Awaitable[T]],
) -> T:
    """Runs `create` once per Idempotency-Key; repeats return `load(first id)`."""
    key = request.headers.get("idempotency-key")
    if key is None:
        return await create()
    if not key or len(key) > MAX_KEY_LENGTH:
        raise UnprocessableError(
            "Idempotency-Key must be 1-255 characters", code="invalid_idempotency_key"
        )
    redis: Redis = request.app.state.redis
    digest = hashlib.sha256(key.encode()).hexdigest()
    slot = "idem:" + str(workspace_id) + ":" + operation + ":" + digest
    if not await redis.set(slot, IN_PROGRESS, nx=True, ex=TTL_SECONDS):
        existing = await redis.get(slot)
        if existing in (None, IN_PROGRESS):
            raise ConflictError(
                "A request with this Idempotency-Key is still in progress",
                code="idempotency_in_progress",
            )
        return await load(uuid.UUID(str(existing)))
    try:
        result = await create()
    except BaseException:
        await redis.delete(slot)  # a failed request may be retried with the same key
        raise
    await redis.set(slot, str(created_id(result)), ex=TTL_SECONDS)
    return result
