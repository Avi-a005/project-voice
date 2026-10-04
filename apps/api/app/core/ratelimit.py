"""Redis-backed sliding-window rate limiter.

The window check and insert happen atomically in a Lua script, so concurrent
API workers share one accurate counter per key. If Redis is unavailable the
limiter fails open (logged) — availability of the API is preferred, and
`/readyz` reports Redis as down so orchestration can react.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.logging import get_logger

log = get_logger(__name__)

_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]
redis.call('ZREMRANGEBYSCORE', key, 0, now - window)
local count = redis.call('ZCARD', key)
if count < limit then
  redis.call('ZADD', key, now, member)
  redis.call('PEXPIRE', key, window)
  return {1, limit - count - 1, 0}
end
local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
local retry = window
if oldest[2] then retry = tonumber(oldest[2]) + window - now end
return {0, 0, retry}
"""


@dataclass(frozen=True, slots=True)
class RateLimitResult:
    allowed: bool
    remaining: int
    retry_after_seconds: int


class RateLimiter:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis
        self._script = redis.register_script(_SLIDING_WINDOW_LUA)

    async def hit(self, key: str, limit: int, window_seconds: int = 60) -> RateLimitResult:
        now_ms = int(time.time() * 1000)
        try:
            allowed, remaining, retry_ms = await self._script(
                keys=[f"rl:{key}"],
                args=[now_ms, window_seconds * 1000, limit, f"{now_ms}:{uuid.uuid4().hex}"],
            )
        except RedisError:
            log.error("rate_limiter_unavailable", key=key)
            return RateLimitResult(allowed=True, remaining=limit, retry_after_seconds=0)
        return RateLimitResult(
            allowed=bool(allowed),
            remaining=int(remaining),
            retry_after_seconds=max(1, -(-int(retry_ms) // 1000)) if not allowed else 0,
        )
