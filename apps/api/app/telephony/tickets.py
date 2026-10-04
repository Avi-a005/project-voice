"""Single-use tokens for call media streams.

Phone providers connect the call audio to /v1/telephony/media/{token}. The token
is random, valid for a few minutes (an outbound call may ring first), usable
once, and only a keyed digest of it is stored in Redis.
"""

from __future__ import annotations

import json
import secrets
import uuid
from dataclasses import dataclass

from redis.asyncio import Redis

from app.core.security import digest_secret

MEDIA_TOKEN_TTL_SECONDS = 180
_PURPOSE = "phone-media-token"


@dataclass(frozen=True, slots=True)
class MediaTicket:
    workspace_id: uuid.UUID
    call_id: uuid.UUID


class MediaTickets:
    def __init__(self, redis: Redis, root_secret: str) -> None:
        self.redis = redis
        self.root_secret = root_secret

    def _key(self, token: str) -> str:
        return "phone:token:" + digest_secret(self.root_secret, _PURPOSE, token)

    async def issue(self, ticket: MediaTicket) -> str:
        token = secrets.token_urlsafe(32)
        value = json.dumps(
            {"workspace_id": str(ticket.workspace_id), "call_id": str(ticket.call_id)}
        )
        await self.redis.set(self._key(token), value, ex=MEDIA_TOKEN_TTL_SECONDS)
        return token

    async def redeem(self, token: str) -> MediaTicket | None:
        if not token or len(token) > 128:
            return None
        raw = await self.redis.getdel(self._key(token))
        if raw is None:
            return None
        data = json.loads(raw)
        return MediaTicket(uuid.UUID(data["workspace_id"]), uuid.UUID(data["call_id"]))
