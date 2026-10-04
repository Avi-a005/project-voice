"""Voice session admission: single-use connection tokens and concurrency limits.

Browsers cannot set headers on WebSocket requests, so the dashboard first
creates a session over authenticated HTTP and receives a random token (valid
60 seconds, usable once) that the WebSocket presents in its URL. Only a keyed
digest of the token is stored in Redis.
"""

from __future__ import annotations

import json
import secrets
import uuid
from dataclasses import dataclass

from redis.asyncio import Redis

from app.core.security import digest_secret

TOKEN_TTL_SECONDS = 60
ACTIVE_TTL_SECONDS = 4 * 3600  # safety net if a process dies without releasing
_PURPOSE = "voice-session-token"


@dataclass(frozen=True, slots=True)
class VoiceTicket:
    conversation_id: uuid.UUID
    workspace_id: uuid.UUID


class VoiceSessionStore:
    def __init__(self, redis: Redis, root_secret: str) -> None:
        self.redis = redis
        self.root_secret = root_secret

    def _key(self, token: str) -> str:
        return "voice:token:" + digest_secret(self.root_secret, _PURPOSE, token)

    async def issue(self, ticket: VoiceTicket) -> str:
        token = secrets.token_urlsafe(32)
        value = json.dumps(
            {
                "conversation_id": str(ticket.conversation_id),
                "workspace_id": str(ticket.workspace_id),
            }
        )
        await self.redis.set(self._key(token), value, ex=TOKEN_TTL_SECONDS)
        return token

    async def redeem(self, token: str) -> VoiceTicket | None:
        """Returns the ticket and invalidates the token (single use)."""
        if not token or len(token) > 128:
            return None
        raw = await self.redis.getdel(self._key(token))
        if raw is None:
            return None
        data = json.loads(raw)
        return VoiceTicket(uuid.UUID(data["conversation_id"]), uuid.UUID(data["workspace_id"]))

    def _active_key(self, workspace_id: uuid.UUID) -> str:
        return "voice:active:" + str(workspace_id)

    async def acquire_slot(self, workspace_id: uuid.UUID, limit: int) -> bool:
        key = self._active_key(workspace_id)
        count = await self.redis.incr(key)
        await self.redis.expire(key, ACTIVE_TTL_SECONDS)
        if count > limit:
            await self.redis.decr(key)
            return False
        return True

    async def active(self, workspace_id: uuid.UUID) -> int:
        """Live voice sessions and phone calls in the workspace."""
        return max(0, int(await self.redis.get(self._active_key(workspace_id)) or 0))

    async def release_slot(self, workspace_id: uuid.UUID) -> None:
        key = self._active_key(workspace_id)
        if await self.redis.decr(key) < 0:
            await self.redis.set(key, 0, ex=ACTIVE_TTL_SECONDS)
