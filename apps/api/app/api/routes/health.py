from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.core.logging import get_logger

router = APIRouter(tags=["health"])
log = get_logger(__name__)
_CHECK_TIMEOUT_SECONDS = 2.0


@router.get("/healthz", summary="Liveness probe")
async def healthz() -> dict[str, str]:
    """Process is up. Does not touch dependencies."""
    return {"status": "ok"}


@router.get("/readyz", summary="Readiness probe", responses={503: {"description": "Not ready"}})
async def readyz(request: Request) -> JSONResponse:
    """Ready to serve traffic: database and Redis are reachable."""
    checks: dict[str, str] = {}

    async def check_db() -> None:
        async with request.app.state.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))

    async def check_redis() -> None:
        await request.app.state.redis.ping()

    for name, check in (("database", check_db), ("redis", check_redis)):
        try:
            await asyncio.wait_for(check(), timeout=_CHECK_TIMEOUT_SECONDS)
            checks[name] = "ok"
        except Exception as exc:  # any failure means "not ready"
            log.warning("readiness_check_failed", check=name, error=type(exc).__name__)
            checks[name] = "unavailable"

    ready = all(status == "ok" for status in checks.values())
    return JSONResponse(
        {"status": "ok" if ready else "unavailable", "checks": checks},
        status_code=200 if ready else 503,
    )
