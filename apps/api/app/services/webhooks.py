"""Webhook endpoints (admin API): create, change, rotate secrets, test, redeliver."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.crypto import Keyring
from app.core.egress import EgressError, parse_destination
from app.core.errors import NotFoundError, UnprocessableError
from app.models import Agent, WebhookDelivery, WebhookEndpoint, Workspace
from app.schemas.webhooks import WebhookCreate, WebhookUpdate
from app.services import audit
from app.services.audit import Actor
from app.webhooks.delivery import seal_secret
from app.webhooks.events import envelope
from app.webhooks.signing import new_secret

MAX_ENDPOINTS_PER_WORKSPACE = 20


class WebhookService:
    def __init__(self, db: AsyncSession, keyring: Keyring, settings: Settings) -> None:
        self.db = db
        self.keyring = keyring
        self.settings = settings

    def _check_url(self, url: str) -> str:
        try:
            destination = parse_destination(url)
        except EgressError as exc:
            raise UnprocessableError("Webhook URL: " + str(exc), code="invalid_url") from exc
        if self.settings.is_production and destination.scheme != "https":
            raise UnprocessableError("Webhook URLs must use https", code="invalid_url")
        return url

    async def _check_agents(self, workspace: Workspace, agent_ids: list[uuid.UUID]) -> list[str]:
        if not agent_ids:
            return []
        found = set(
            await self.db.scalars(
                select(Agent.id).where(Agent.workspace_id == workspace.id, Agent.id.in_(agent_ids))
            )
        )
        missing = [str(a) for a in agent_ids if a not in found]
        if missing:
            raise UnprocessableError("Unknown agents: " + ", ".join(missing), code="unknown_agents")
        return sorted({str(a) for a in agent_ids})

    async def list_all(self, workspace: Workspace) -> list[WebhookEndpoint]:
        rows = await self.db.scalars(
            select(WebhookEndpoint)
            .where(WebhookEndpoint.workspace_id == workspace.id)
            .order_by(WebhookEndpoint.created_at)
        )
        return list(rows)

    async def get(self, workspace: Workspace, endpoint_id: uuid.UUID) -> WebhookEndpoint:
        endpoint = await self.db.get(WebhookEndpoint, endpoint_id)
        if endpoint is None or endpoint.workspace_id != workspace.id:
            raise NotFoundError("Webhook not found")
        return endpoint

    async def create(
        self, workspace: Workspace, body: WebhookCreate, user_id: uuid.UUID | None, actor: Actor
    ) -> tuple[WebhookEndpoint, str]:
        if len(await self.list_all(workspace)) >= MAX_ENDPOINTS_PER_WORKSPACE:
            raise UnprocessableError(
                f"A workspace can have at most {MAX_ENDPOINTS_PER_WORKSPACE} webhooks",
                code="too_many_webhooks",
            )
        endpoint = WebhookEndpoint(
            id=uuid.uuid4(),
            workspace_id=workspace.id,
            url=self._check_url(body.url),
            description=body.description,
            events=body.events,
            agent_ids=await self._check_agents(workspace, body.agent_ids),
            enabled=True,
            created_by_user_id=user_id,
        )
        secret = new_secret()
        seal_secret(self.keyring, endpoint, secret)
        self.db.add(endpoint)
        self._audit(actor, "webhook.created", endpoint, {"url": endpoint.url})
        await self.db.commit()
        await self.db.refresh(endpoint)
        return endpoint, secret

    async def update(
        self, workspace: Workspace, endpoint_id: uuid.UUID, body: WebhookUpdate, actor: Actor
    ) -> WebhookEndpoint:
        endpoint = await self.get(workspace, endpoint_id)
        changes = body.model_dump(exclude_unset=True, exclude_none=True)
        if "url" in changes:
            endpoint.url = self._check_url(changes["url"])
        if "description" in changes:
            endpoint.description = changes["description"]
        if "events" in changes:
            endpoint.events = changes["events"]
        if body.agent_ids is not None:
            endpoint.agent_ids = await self._check_agents(workspace, body.agent_ids)
        if "enabled" in changes:
            endpoint.enabled = changes["enabled"]
            endpoint.disabled_reason = None
            if endpoint.enabled:
                endpoint.failures_in_a_row = 0
                endpoint.failing_since = None
        self._audit(actor, "webhook.updated", endpoint, {"changes": sorted(changes)})
        await self.db.commit()
        await self.db.refresh(endpoint)
        return endpoint

    async def rotate(
        self, workspace: Workspace, endpoint_id: uuid.UUID, actor: Actor
    ) -> tuple[WebhookEndpoint, str]:
        endpoint = await self.get(workspace, endpoint_id)
        secret = new_secret()
        seal_secret(self.keyring, endpoint, secret)
        self._audit(actor, "webhook.secret_rotated", endpoint, {})
        await self.db.commit()
        await self.db.refresh(endpoint)
        return endpoint, secret

    async def delete(self, workspace: Workspace, endpoint_id: uuid.UUID, actor: Actor) -> None:
        endpoint = await self.get(workspace, endpoint_id)
        self._audit(actor, "webhook.deleted", endpoint, {"url": endpoint.url})
        await self.db.delete(endpoint)
        await self.db.commit()

    async def send_test(self, workspace: Workspace, endpoint_id: uuid.UUID) -> WebhookDelivery:
        """Queues a webhook.test event for this endpoint only."""
        endpoint = await self.get(workspace, endpoint_id)
        if not endpoint.enabled:
            raise UnprocessableError("Enable the webhook first", code="webhook_disabled")
        event_id = uuid.uuid4()
        delivery = WebhookDelivery(
            id=uuid.uuid4(),
            workspace_id=workspace.id,
            endpoint_id=endpoint.id,
            event_id=event_id,
            event_type="webhook.test",
            payload=envelope(
                event_id,
                "webhook.test",
                workspace.id,
                {"message": "This is a test event from the dashboard or API."},
            ),
            status="pending",
            next_attempt_at=datetime.now(UTC),
        )
        self.db.add(delivery)
        await self.db.commit()
        return delivery

    async def deliveries(
        self, workspace: Workspace, endpoint_id: uuid.UUID, limit: int
    ) -> list[WebhookDelivery]:
        endpoint = await self.get(workspace, endpoint_id)
        rows = await self.db.scalars(
            select(WebhookDelivery)
            .where(WebhookDelivery.endpoint_id == endpoint.id)
            .order_by(WebhookDelivery.created_at.desc())
            .limit(limit)
        )
        return list(rows)

    async def redeliver(self, workspace: Workspace, delivery_id: uuid.UUID) -> WebhookDelivery:
        """Sends a finished delivery again, with the same event id."""
        delivery = await self.db.get(WebhookDelivery, delivery_id)
        if delivery is None or delivery.workspace_id != workspace.id:
            raise NotFoundError("Delivery not found")
        if delivery.status in ("pending", "delivering"):
            raise UnprocessableError("This delivery is still being sent", code="delivery_busy")
        delivery.status = "pending"
        delivery.attempts = 0
        delivery.error = None
        delivery.next_attempt_at = datetime.now(UTC)
        await self.db.commit()
        await self.db.refresh(delivery)
        return delivery

    def _audit(
        self, actor: Actor, action: str, endpoint: WebhookEndpoint, details: dict[str, Any]
    ) -> None:
        audit.record(
            self.db,
            actor,
            action,
            workspace_id=endpoint.workspace_id,
            target_type="webhook",
            target_id=endpoint.id,
            details=details,
        )
