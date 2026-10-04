"""Event catalog and the transactional outbox.

`emit` adds one delivery row per subscribed endpoint to the caller's database
session, so the event is stored in the same transaction as the change that
caused it: it is delivered if and only if that change is committed.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.logging import get_logger
from app.models import WebhookDelivery, WebhookEndpoint

log = get_logger(__name__)

EVENT_TYPES: dict[str, str] = {
    "conversation.started": "A conversation started (text, browser voice or phone).",
    "conversation.ended": "A voice or phone conversation ended (with message count and length).",
    "call.answered": "A phone call was connected to an agent.",
    "call.ended": "A phone call finished (completed, busy, no answer, failed or canceled).",
    "campaign.completed": "A campaign called every contact.",
    "campaign.paused": "A campaign paused itself because it cannot place calls.",
    "knowledge.document.ready": "A knowledge base document was indexed.",
    "knowledge.document.failed": "A knowledge base document could not be indexed.",
    "usage.threshold_reached": "The workspace used an alert percentage of a monthly limit.",
    "webhook.test": "A test event sent from the dashboard or API.",
}

# Wakes the delivery worker of this process when events are emitted.
_wake: asyncio.Event | None = None


def set_wake_event(event: asyncio.Event | None) -> None:
    global _wake
    _wake = event


def envelope(
    event_id: uuid.UUID, event_type: str, workspace_id: uuid.UUID, data: Any
) -> dict[str, Any]:
    return {
        "id": str(event_id),
        "type": event_type,
        "created_at": datetime.now(UTC).isoformat(),
        "workspace_id": str(workspace_id),
        "data": data,
    }


def subscribed(
    endpoint: WebhookEndpoint, event_type: str, data: dict[str, Any] | None = None
) -> bool:
    if not endpoint.enabled or ("*" not in endpoint.events and event_type not in endpoint.events):
        return False
    agent_id = (data or {}).get("agent_id")
    if endpoint.agent_ids and agent_id is not None:
        return str(agent_id) in endpoint.agent_ids
    return True


async def emit(
    db: AsyncSession, workspace_id: uuid.UUID, event_type: str, data: dict[str, Any]
) -> int:
    """Queues the event for every subscribed endpoint (committed by the caller)."""
    if event_type not in EVENT_TYPES:
        raise ValueError("unknown webhook event: " + event_type)
    endpoints = await db.scalars(
        select(WebhookEndpoint).where(
            WebhookEndpoint.workspace_id == workspace_id, WebhookEndpoint.enabled.is_(True)
        )
    )
    event_id = uuid.uuid4()
    payload = envelope(event_id, event_type, workspace_id, data)
    count = 0
    for endpoint in endpoints:
        if subscribed(endpoint, event_type, data):
            db.add(
                WebhookDelivery(
                    id=uuid.uuid4(),
                    workspace_id=workspace_id,
                    endpoint_id=endpoint.id,
                    event_id=event_id,
                    event_type=event_type,
                    payload=payload,
                    status="pending",
                    next_attempt_at=datetime.now(UTC),
                )
            )
            count += 1
    if count and _wake is not None:
        _wake.set()
    return count


async def emit_now(
    sessionmaker: async_sessionmaker[AsyncSession],
    workspace_id: uuid.UUID,
    event_type: str,
    data: dict[str, Any],
) -> None:
    """Emits in its own transaction, for events after the change was committed.
    Never raises: an event must not break the work that caused it."""
    try:
        async with sessionmaker() as db:
            if await emit(db, workspace_id, event_type, data):
                await db.commit()
    except Exception:
        log.exception("webhook_emit_failed", event_type=event_type)
