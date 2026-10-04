"""Writes usage events. Metering must never break a conversation, so failures
are logged and swallowed."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.logging import get_logger
from app.core.telemetry import record_usage_metric
from app.models import UsageEvent

log = get_logger(__name__)


def usage_event(
    *,
    workspace_id: uuid.UUID,
    kind: str,
    source: str,
    provider: str,
    credential_id: uuid.UUID | None = None,
    agent_id: uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
    model: str | None = None,
    input_tokens: int = 0,
    output_tokens: int = 0,
    characters: int = 0,
    seconds: float = 0.0,
    requests: int = 1,
    estimated: bool = False,
) -> UsageEvent:
    event = UsageEvent(
        id=uuid.uuid4(),
        workspace_id=workspace_id,
        agent_id=agent_id,
        conversation_id=conversation_id,
        credential_id=credential_id,
        provider=provider[:32],
        kind=kind,
        source=source,
        model=(model or None) and model[:120],
        input_tokens=max(0, int(input_tokens)),
        output_tokens=max(0, int(output_tokens)),
        characters=max(0, int(characters)),
        seconds=max(0.0, float(seconds)),
        requests=max(0, int(requests)),
        estimated=estimated,
    )
    record_usage_metric(event)
    return event


def has_quantity(event: UsageEvent) -> bool:
    return bool(event.input_tokens or event.output_tokens or event.characters or event.seconds)


async def save_usage(
    sessionmaker: async_sessionmaker[AsyncSession], events: list[UsageEvent]
) -> None:
    events = [e for e in events if has_quantity(e)]
    if not events:
        return
    try:
        async with sessionmaker() as db:
            db.add_all(events)
            await db.commit()
    except Exception:
        log.exception("usage_save_failed", events=len(events))


def estimate_tokens(text_chars: int) -> int:
    """About four characters per token for English text (used when a provider
    does not report token counts)."""
    return max(1, round(text_chars / 4)) if text_chars else 0


def snapshot_credential(config: dict[str, Any], key: str) -> uuid.UUID | None:
    """Credential id of one kind (llm, stt, voice) from a frozen agent config."""
    value = (config.get(key) or {}).get("credential_id")
    try:
        return uuid.UUID(str(value)) if value else None
    except ValueError:
        return None
