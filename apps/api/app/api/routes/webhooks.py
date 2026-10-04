from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, status

from app.api.deps import AdminCtx, DbDep
from app.models import WebhookDelivery, WebhookEndpoint
from app.schemas.webhooks import (
    DeliveryOut,
    EventTypeOut,
    WebhookCreate,
    WebhookOut,
    WebhookUpdate,
    WebhookWithSecret,
)
from app.services.webhooks import WebhookService
from app.webhooks.events import EVENT_TYPES

router = APIRouter(tags=["webhooks"])


def get_webhook_service(request: Request, db: DbDep) -> WebhookService:
    return WebhookService(db, request.app.state.keyring, request.app.state.settings)


WebhookDep = Annotated[WebhookService, Depends(get_webhook_service)]


def _out(endpoint: WebhookEndpoint) -> WebhookOut:
    return WebhookOut.model_validate(endpoint)


def _with_secret(endpoint: WebhookEndpoint, secret: str) -> WebhookWithSecret:
    return WebhookWithSecret(**_out(endpoint).model_dump(), secret=secret)


def _delivery(delivery: WebhookDelivery) -> DeliveryOut:
    out = DeliveryOut.model_validate(delivery)
    if delivery.status in ("succeeded", "failed"):
        out.next_attempt_at = None
    return out


@router.get("/webhooks/event-types", summary="Events a webhook can subscribe to")
async def list_event_types(ctx: AdminCtx) -> list[EventTypeOut]:
    return [EventTypeOut(type=t, description=d) for t, d in EVENT_TYPES.items()]


@router.get("/webhooks", summary="List webhooks (secrets are never returned)")
async def list_webhooks(ctx: AdminCtx, service: WebhookDep) -> list[WebhookOut]:
    return [_out(e) for e in await service.list_all(ctx.workspace)]


@router.post(
    "/webhooks",
    status_code=status.HTTP_201_CREATED,
    summary="Create a webhook; the signing secret is returned once",
)
async def create_webhook(
    body: WebhookCreate, ctx: AdminCtx, service: WebhookDep
) -> WebhookWithSecret:
    user_id = ctx.principal.user.id if ctx.principal.user else None
    endpoint, secret = await service.create(ctx.workspace, body, user_id, ctx.actor)
    return _with_secret(endpoint, secret)


@router.get("/webhooks/{webhook_id}", summary="Get a webhook")
async def get_webhook(webhook_id: uuid.UUID, ctx: AdminCtx, service: WebhookDep) -> WebhookOut:
    return _out(await service.get(ctx.workspace, webhook_id))


@router.patch("/webhooks/{webhook_id}", summary="Change the URL or events, or enable/disable")
async def update_webhook(
    webhook_id: uuid.UUID, body: WebhookUpdate, ctx: AdminCtx, service: WebhookDep
) -> WebhookOut:
    return _out(await service.update(ctx.workspace, webhook_id, body, ctx.actor))


@router.delete(
    "/webhooks/{webhook_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete a webhook"
)
async def delete_webhook(webhook_id: uuid.UUID, ctx: AdminCtx, service: WebhookDep) -> None:
    await service.delete(ctx.workspace, webhook_id, ctx.actor)


@router.post(
    "/webhooks/{webhook_id}/rotate-secret",
    summary="Replace the signing secret; the new one is returned once",
)
async def rotate_webhook_secret(
    webhook_id: uuid.UUID, ctx: AdminCtx, service: WebhookDep
) -> WebhookWithSecret:
    endpoint, secret = await service.rotate(ctx.workspace, webhook_id, ctx.actor)
    return _with_secret(endpoint, secret)


@router.post("/webhooks/{webhook_id}/test", summary="Send a webhook.test event now")
async def test_webhook(
    webhook_id: uuid.UUID, request: Request, ctx: AdminCtx, service: WebhookDep
) -> DeliveryOut:
    delivery = await service.send_test(ctx.workspace, webhook_id)
    await request.app.state.webhook_worker.drain()
    await service.db.refresh(delivery)
    return _delivery(delivery)


@router.get("/webhooks/{webhook_id}/deliveries", summary="Recent deliveries, newest first")
async def list_webhook_deliveries(
    webhook_id: uuid.UUID,
    ctx: AdminCtx,
    service: WebhookDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[DeliveryOut]:
    return [_delivery(d) for d in await service.deliveries(ctx.workspace, webhook_id, limit)]


@router.post("/webhook-deliveries/{delivery_id}/redeliver", summary="Send a delivery again")
async def redeliver_webhook(
    delivery_id: uuid.UUID, ctx: AdminCtx, service: WebhookDep
) -> DeliveryOut:
    return _delivery(await service.redeliver(ctx.workspace, delivery_id))
