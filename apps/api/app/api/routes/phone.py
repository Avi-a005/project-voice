from __future__ import annotations

import ipaddress
import uuid
from datetime import datetime
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Query, Request, status

from app.api.deps import AdminCtx, DbDep, MemberCtx, ViewerCtx, rate_limit_provider_ops
from app.api.idempotency import run_once
from app.core.egress import classify
from app.models import Campaign, PhoneCall, PhoneNumber
from app.schemas.telephony import (
    CallCreate,
    CallOut,
    CampaignAction,
    CampaignCreate,
    CampaignOut,
    CampaignUpdate,
    ConnectNumberOut,
    ContactCounts,
    ContactOut,
    ContactsAdd,
    ContactsAddOut,
    OwnedNumberOut,
    PhoneNumberCreate,
    PhoneNumberOut,
    PhoneNumberUpdate,
    TelephonySetupOut,
)
from app.services.phone import PhoneService
from app.usage.costs import conversation_costs

router = APIRouter(tags=["phone"])
ProviderOps = [Depends(rate_limit_provider_ops)]


def get_phone_service(request: Request, db: DbDep) -> PhoneService:
    return PhoneService(db, request.app.state)


PhoneDep = Annotated[PhoneService, Depends(get_phone_service)]


async def _number_out(service: PhoneService, number: PhoneNumber) -> PhoneNumberOut:
    inbound, events = service.urls_for(number)
    return PhoneNumberOut(
        id=number.id,
        credential_id=number.credential_id,
        provider=await service.provider_of(number),
        number=number.number,
        label=number.label,
        provider_ref=number.provider_ref,
        inbound_agent_id=number.inbound_agent_id,
        inbound_enabled=number.inbound_enabled,
        inbound_url=inbound,
        events_url=events,
        created_at=number.created_at,
    )


def _call_out(call: PhoneCall, cost: float | None = None) -> CallOut:
    return CallOut.model_validate(call).model_copy(update={"cost": cost})


async def _with_costs(service: PhoneService, calls: list[PhoneCall]) -> list[CallOut]:
    if not calls:
        return []
    ids = [c.conversation_id for c in calls if c.conversation_id]
    costs = await conversation_costs(service.db, calls[0].workspace_id, ids)
    return [
        _call_out(c, costs.get(c.conversation_id) if c.conversation_id else None) for c in calls
    ]


def _campaign_out(campaign: Campaign, counts: ContactCounts) -> CampaignOut:
    return CampaignOut(
        id=campaign.id,
        name=campaign.name,
        agent_id=campaign.agent_id,
        agent_version=campaign.agent_version,
        phone_number_id=campaign.phone_number_id,
        status=campaign.status,
        max_concurrent=campaign.max_concurrent,
        max_attempts=campaign.max_attempts,
        retry_minutes=campaign.retry_minutes,
        window_start=campaign.window_start,
        window_end=campaign.window_end,
        timezone=campaign.timezone,
        last_error=campaign.last_error,
        contacts=counts,
        created_at=campaign.created_at,
        updated_at=campaign.updated_at,
    )


# --- Setup -----------------------------------------------------------------------


def _local_host(host: str) -> bool:
    host = host.lower().rstrip(".")
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        return True
    try:
        return classify(ipaddress.ip_address(host)) != "public"
    except ValueError:
        return "." not in host  # a bare name like "api" only resolves inside a network


@router.get("/telephony/setup", summary="The public URL phone providers must reach")
async def get_telephony_setup(request: Request, ctx: ViewerCtx) -> TelephonySetupOut:
    url = request.app.state.settings.telephony_url
    parts = urlsplit(url)
    host = parts.hostname or ""
    reachable = parts.scheme == "https" and not _local_host(host)
    message = (
        "Phone providers can reach this address."
        if reachable
        else "Phone providers need a public https:// address. Set TELEPHONY_PUBLIC_URL "
        "(or PUBLIC_URL) to your domain or a tunnel such as Cloudflare Tunnel."
    )
    return TelephonySetupOut(public_url=url, reachable=reachable, message=message)


# --- Numbers ---------------------------------------------------------------------


@router.get("/phone-numbers", summary="List phone numbers")
async def list_numbers(ctx: ViewerCtx, service: PhoneDep) -> list[PhoneNumberOut]:
    return [await _number_out(service, n) for n in await service.list_numbers(ctx.workspace)]


@router.post("/phone-numbers", status_code=status.HTTP_201_CREATED, summary="Add a phone number")
async def create_number(
    body: PhoneNumberCreate, ctx: AdminCtx, service: PhoneDep
) -> PhoneNumberOut:
    return await _number_out(service, await service.create_number(ctx.workspace, body, ctx.actor))


@router.get("/phone-numbers/{number_id}", summary="Get a phone number")
async def get_number(number_id: uuid.UUID, ctx: ViewerCtx, service: PhoneDep) -> PhoneNumberOut:
    return await _number_out(service, await service.get_number(ctx.workspace, number_id))


@router.patch(
    "/phone-numbers/{number_id}", summary="Change the label or the agent that answers calls"
)
async def update_number(
    number_id: uuid.UUID, body: PhoneNumberUpdate, ctx: AdminCtx, service: PhoneDep
) -> PhoneNumberOut:
    number = await service.update_number(ctx.workspace, number_id, body, ctx.actor)
    return await _number_out(service, number)


@router.delete(
    "/phone-numbers/{number_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a phone number from the workspace (the provider keeps it)",
)
async def delete_number(number_id: uuid.UUID, ctx: AdminCtx, service: PhoneDep) -> None:
    await service.delete_number(ctx.workspace, number_id, ctx.actor)


@router.post(
    "/phone-numbers/{number_id}/connect",
    dependencies=ProviderOps,
    summary="Point the provider's incoming-call webhook at the platform",
)
async def connect_number(
    number_id: uuid.UUID, ctx: AdminCtx, service: PhoneDep
) -> ConnectNumberOut:
    configured, inbound, events = await service.connect_number(ctx.workspace, number_id, ctx.actor)
    message = (
        "Incoming calls now reach the platform."
        if configured
        else "Set these URLs in the provider's application settings."
    )
    return ConnectNumberOut(
        configured=configured, inbound_url=inbound, events_url=events, message=message
    )


@router.get(
    "/credentials/{credential_id}/phone-numbers",
    dependencies=ProviderOps,
    summary="Numbers on a phone account (for import)",
)
async def list_owned_numbers(
    credential_id: uuid.UUID, ctx: AdminCtx, service: PhoneDep
) -> list[OwnedNumberOut]:
    return [
        OwnedNumberOut(number=n.number, provider_ref=n.provider_ref, label=n.label, added=added)
        for n, added in await service.owned_numbers(ctx.workspace, credential_id)
    ]


# --- Calls -----------------------------------------------------------------------


@router.get("/calls", summary="List phone calls, newest first")
async def list_calls(
    ctx: ViewerCtx,
    service: PhoneDep,
    agent_id: uuid.UUID | None = None,
    campaign_id: uuid.UUID | None = None,
    before: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[CallOut]:
    calls = await service.list_calls(
        ctx.workspace, agent_id=agent_id, campaign_id=campaign_id, before=before, limit=limit
    )
    return await _with_costs(service, calls)


@router.post(
    "/calls",
    status_code=status.HTTP_201_CREATED,
    dependencies=ProviderOps,
    summary="Call a phone number with an agent",
    description=(
        "Send an `Idempotency-Key` header to make retries safe: repeating the request "
        "with the same key returns the first call instead of dialing again."
    ),
)
async def place_call(
    body: CallCreate, request: Request, ctx: MemberCtx, service: PhoneDep
) -> CallOut:
    call = await run_once(
        request,
        ctx.workspace.id,
        "calls",
        lambda: service.place_call(ctx.workspace, body, ctx.actor),
        lambda c: c.id,
        lambda call_id: service.get_call(ctx.workspace, call_id),
    )
    return _call_out(call)


@router.get("/calls/{call_id}", summary="Get a phone call")
async def get_call(call_id: uuid.UUID, ctx: ViewerCtx, service: PhoneDep) -> CallOut:
    return (await _with_costs(service, [await service.get_call(ctx.workspace, call_id)]))[0]


@router.post("/calls/{call_id}/hangup", dependencies=ProviderOps, summary="End a phone call")
async def hang_up_call(call_id: uuid.UUID, ctx: MemberCtx, service: PhoneDep) -> CallOut:
    return _call_out(await service.hang_up(ctx.workspace, call_id))


# --- Campaigns -------------------------------------------------------------------


@router.get("/campaigns", summary="List campaigns")
async def list_campaigns(ctx: ViewerCtx, service: PhoneDep) -> list[CampaignOut]:
    campaigns = await service.list_campaigns(ctx.workspace)
    counts = await service.counts([c.id for c in campaigns])
    return [_campaign_out(c, counts[c.id]) for c in campaigns]


@router.post("/campaigns", status_code=status.HTTP_201_CREATED, summary="Create a campaign")
async def create_campaign(body: CampaignCreate, ctx: AdminCtx, service: PhoneDep) -> CampaignOut:
    user_id = ctx.principal.user.id if ctx.principal.user else None
    campaign = await service.create_campaign(ctx.workspace, body, user_id, ctx.actor)
    return _campaign_out(campaign, ContactCounts())


@router.get("/campaigns/{campaign_id}", summary="Get a campaign")
async def get_campaign(campaign_id: uuid.UUID, ctx: ViewerCtx, service: PhoneDep) -> CampaignOut:
    campaign = await service.get_campaign(ctx.workspace, campaign_id)
    return _campaign_out(campaign, (await service.counts([campaign.id]))[campaign.id])


@router.patch("/campaigns/{campaign_id}", summary="Change a draft or paused campaign")
async def update_campaign(
    campaign_id: uuid.UUID, body: CampaignUpdate, ctx: AdminCtx, service: PhoneDep
) -> CampaignOut:
    campaign = await service.update_campaign(ctx.workspace, campaign_id, body, ctx.actor)
    return _campaign_out(campaign, (await service.counts([campaign.id]))[campaign.id])


@router.delete(
    "/campaigns/{campaign_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a campaign that is not running",
)
async def delete_campaign(campaign_id: uuid.UUID, ctx: AdminCtx, service: PhoneDep) -> None:
    await service.delete_campaign(ctx.workspace, campaign_id, ctx.actor)


@router.post(
    "/campaigns/{campaign_id}/contacts",
    summary="Add contacts (JSON list or CSV with a phone column)",
)
async def add_contacts(
    campaign_id: uuid.UUID, body: ContactsAdd, ctx: AdminCtx, service: PhoneDep
) -> ContactsAddOut:
    added, skipped, errors = await service.add_contacts(ctx.workspace, campaign_id, body)
    return ContactsAddOut(added=added, skipped=skipped, errors=errors)


@router.get("/campaigns/{campaign_id}/contacts", summary="List a campaign's contacts")
async def list_contacts(
    campaign_id: uuid.UUID,
    ctx: ViewerCtx,
    service: PhoneDep,
    status_filter: Annotated[str | None, Query(alias="status", max_length=16)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ContactOut]:
    contacts = await service.list_contacts(
        ctx.workspace, campaign_id, status=status_filter, limit=limit, offset=offset
    )
    return [ContactOut.model_validate(c) for c in contacts]


# Registered last so "/campaigns/{id}/contacts" is matched first.
@router.post("/campaigns/{campaign_id}/{action}", summary="Start, pause or cancel a campaign")
async def campaign_action(
    campaign_id: uuid.UUID, action: CampaignAction, ctx: AdminCtx, service: PhoneDep
) -> CampaignOut:
    campaign = await service.act(ctx.workspace, campaign_id, action, ctx.actor)
    return _campaign_out(campaign, (await service.counts([campaign.id]))[campaign.id])
