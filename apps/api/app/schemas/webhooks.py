from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import Field, field_validator

from app.schemas.common import ApiModel, RequestModel


def _check_events(value: list[str] | None) -> list[str] | None:
    if value is None:
        return None
    from app.webhooks.events import EVENT_TYPES

    unknown = sorted(set(value) - set(EVENT_TYPES) - {"*"})
    if unknown:
        raise ValueError("Unknown event types: " + ", ".join(unknown))
    if not value:
        raise ValueError("Choose at least one event type (or * for all)")
    return sorted(set(value))


class WebhookCreate(RequestModel):
    url: str = Field(min_length=8, max_length=2000)
    description: str = Field(default="", max_length=300)
    events: list[str] = Field(default_factory=lambda: ["*"], max_length=50)
    agent_ids: list[uuid.UUID] = Field(
        default_factory=list,
        max_length=100,
        description="Only events about these agents (empty = all). Events without an agent "
        "(campaigns, knowledge) are always sent.",
    )

    _events = field_validator("events")(_check_events)


class WebhookUpdate(RequestModel):
    url: str | None = Field(default=None, min_length=8, max_length=2000)
    description: str | None = Field(default=None, max_length=300)
    events: list[str] | None = Field(default=None, max_length=50)
    agent_ids: list[uuid.UUID] | None = Field(default=None, max_length=100)
    enabled: bool | None = None

    _events = field_validator("events")(_check_events)


class WebhookOut(ApiModel):
    id: uuid.UUID
    url: str
    description: str
    events: list[str]
    agent_ids: list[uuid.UUID]
    enabled: bool
    disabled_reason: str | None
    failing_since: datetime | None
    secret_hint: str
    created_at: datetime
    updated_at: datetime
    last_success_at: datetime | None
    last_failure_at: datetime | None
    failures_in_a_row: int


class WebhookWithSecret(WebhookOut):
    secret: str = Field(description="Signing secret. Shown only now; store it safely.")


class EventTypeOut(ApiModel):
    type: str
    description: str


class DeliveryOut(ApiModel):
    id: uuid.UUID
    endpoint_id: uuid.UUID
    event_id: uuid.UUID
    event_type: str
    status: str
    attempts: int
    next_attempt_at: datetime | None
    response_status: int | None
    response_ms: int | None
    error: str | None
    created_at: datetime
    delivered_at: datetime | None
    payload: dict[str, Any]
