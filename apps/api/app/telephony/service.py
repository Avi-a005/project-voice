"""Phone calls: incoming calls, outbound dialing, status tracking and the media
stream that connects a call to the voice pipeline.

Provider webhooks are public endpoints. Every one is verified with the
provider's signature scheme (the account's auth token, public key or signature
secret) before anything is read from it, and the account (credential) or call
id in the URL decides whose data it can touch.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from fastapi import WebSocket
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.config import AgentConfig
from app.core.config import Settings
from app.core.errors import (
    ForbiddenError,
    NotFoundError,
    UnprocessableError,
)
from app.core.logging import get_logger
from app.core.telemetry import PHONE_CALLS, span_between
from app.models import (
    Agent,
    Campaign,
    CampaignContact,
    Conversation,
    ConversationMessage,
    PhoneCall,
    PhoneNumber,
    ProviderCredential,
    Workspace,
)
from app.providers.errors import ProviderError
from app.providers.interfaces import ProviderKind
from app.services.agents import AgentService
from app.services.audit import Actor
from app.services.conversations import ConversationService
from app.services.credentials import CredentialService, to_app_error
from app.services.voice_sessions import VoiceSessionStore
from app.telephony.base import (
    HANGUP_AFTER_SPEAK,
    CallEvent,
    CallStatus,
    CallUrls,
    TelephonyError,
    TelephonyProvider,
    WebhookReply,
    WebhookRequest,
)
from app.telephony.tickets import MediaTicket, MediaTickets
from app.usage.budget import BudgetGuard
from app.usage.recorder import usage_event
from app.voice.services import VoiceConfigError, build_services
from app.voice.session import VoiceSession
from app.voice.setup import prepare_session, voice_policy
from app.webhooks.events import emit

log = get_logger(__name__)
E164 = re.compile(r"^\+[1-9]\d{6,14}$")
SYSTEM = Actor("system", None)
STREAM_START_TIMEOUT_SECONDS = 10
UNAVAILABLE = "Sorry, this number is not taking calls right now. Please try again later."
BUSY = "Sorry, all our lines are busy right now. Please call again in a few minutes."


def valid_number(value: str) -> str:
    number = re.sub(r"[\s().-]", "", value or "")
    if not E164.match(number):
        raise UnprocessableError(
            "Phone numbers must be in international format, for example +14155550123",
            code="invalid_phone_number",
        )
    return number


@dataclass(frozen=True, slots=True)
class CallContext:
    call: PhoneCall
    credential: ProviderCredential
    provider: TelephonyProvider


class TelephonyService:
    """Works for one request (or one worker tick) with its own DB session."""

    def __init__(self, db: AsyncSession, state: Any) -> None:
        self.db = db
        self.state = state
        self.settings: Settings = state.settings
        self.credentials = CredentialService(db, state.keyring, state.provider_http)
        self.tickets = MediaTickets(state.redis, self.settings.secret_key.get_secret_value())
        self.slots = VoiceSessionStore(state.redis, self.settings.secret_key.get_secret_value())

    # --- URLs --------------------------------------------------------------

    def url(self, path: str) -> str:
        return self.settings.telephony_url + "/v1/telephony" + path

    def media_url(self, token: str) -> str:
        base = self.url("/media/" + token)
        if base.startswith("https://"):
            return "wss://" + base[len("https://") :]
        return "ws://" + base[len("http://") :] if base.startswith("http://") else base

    def account_urls(self, credential_id: uuid.UUID) -> tuple[str, str]:
        prefix = "/accounts/" + str(credential_id)
        return self.url(prefix + "/inbound"), self.url(prefix + "/events")

    async def call_urls(self, call: PhoneCall) -> CallUrls:
        token = await self.tickets.issue(MediaTicket(call.workspace_id, call.id))
        prefix = "/calls/" + str(call.id)
        return CallUrls(
            answer=self.url(prefix + "/answer"),
            events=self.url(prefix + "/events"),
            media=self.media_url(token),
        )

    # --- Accounts --------------------------------------------------------

    def provider_for(self, credential: ProviderCredential) -> TelephonyProvider:
        return self.credentials.telephony_for(credential)

    async def phone_credential(
        self, workspace_id: uuid.UUID, credential_id: uuid.UUID
    ) -> ProviderCredential:
        credential = await self.credentials.repo.get_in_workspace(workspace_id, credential_id)
        if credential is None or not self._is_phone(credential):
            raise NotFoundError("Phone account not found")
        return credential

    @staticmethod
    def _is_phone(credential: ProviderCredential) -> bool:
        from app.providers.catalog import get_spec

        spec = get_spec(credential.provider)
        return spec is not None and ProviderKind.TELEPHONY in spec.kinds

    # --- Agent checks ----------------------------------------------------

    async def check_agent(
        self, workspace: Workspace, agent: Agent, version: int | None
    ) -> AgentConfig:
        """Fails early (before a phone rings) when the agent cannot take calls."""
        try:
            await BudgetGuard(self.state.redis).check(self.db, workspace.id)
        except ForbiddenError as exc:
            raise UnprocessableError(exc.detail, code="usage_limit_reached") from exc
        agents = AgentService(self.db)
        config = await agents.resolve_config(agent, version)
        try:
            await build_services(
                self.db,
                self.state.keyring,
                self.state.provider_http,
                voice_policy(self.settings),
                workspace.id,
                config,
            )
        except VoiceConfigError as exc:
            raise UnprocessableError(str(exc), code="voice_not_configured") from exc
        return config

    # --- Outbound --------------------------------------------------------

    async def dial(
        self,
        workspace: Workspace,
        *,
        agent: Agent,
        number: PhoneNumber,
        to: str,
        variables: dict[str, str],
        version: int | None,
        campaign: Campaign | None = None,
        contact: CampaignContact | None = None,
    ) -> PhoneCall:
        """Places an outbound call. Provider errors are recorded on the call and
        raised (as HTTP errors) to the caller."""
        to = valid_number(to)
        credential = await self.phone_credential(workspace.id, number.credential_id)
        provider = self.provider_for(credential)
        await self.check_agent(workspace, agent, version)
        call = PhoneCall(
            id=uuid.uuid4(),
            workspace_id=workspace.id,
            phone_number_id=number.id,
            credential_id=credential.id,
            agent_id=agent.id,
            agent_version=version,
            campaign_id=campaign.id if campaign else None,
            contact_id=contact.id if contact else None,
            provider=credential.provider,
            direction="outbound",
            from_number=number.number,
            to_number=to,
            status=CallStatus.QUEUED.value,
            variables={**variables, "phone_number": to},
        )
        self.db.add(call)
        await self.db.commit()
        urls = await self.call_urls(call)
        try:
            call.provider_call_id = await provider.place_call(
                to,
                number.number,
                urls,
                detect_machine=campaign is not None and campaign.voicemail_action != "continue",
            )
        except ProviderError as exc:
            await self.finish(call, CallStatus.FAILED, error=exc.message)
            raise to_app_error(exc) from exc
        await self.db.commit()
        log.info("phone_call_placed", call_id=str(call.id), provider=call.provider)
        return call

    async def hang_up(self, call: PhoneCall) -> PhoneCall:
        if CallStatus(call.status).final:
            return call
        if call.provider_call_id and call.credential_id:
            credential = await self.phone_credential(call.workspace_id, call.credential_id)
            try:
                await self.provider_for(credential).hang_up(call.provider_call_id)
            except ProviderError as exc:
                raise to_app_error(exc) from exc
        if call.answered_at is None:
            await self.finish(call, CallStatus.CANCELED)
        return call

    # --- Webhooks ----------------------------------------------------------

    async def _verified(
        self, credential: ProviderCredential, request: WebhookRequest
    ) -> tuple[TelephonyProvider, CallEvent]:
        provider = self.provider_for(credential)
        if not provider.check_signature(request):
            log.warning("telephony_webhook_rejected", credential_id=str(credential.id))
            raise ForbiddenError("Webhook signature is invalid", code="invalid_signature")
        try:
            return provider, provider.parse_event(request)
        except TelephonyError as exc:
            raise UnprocessableError(str(exc), code="invalid_webhook") from exc

    async def account_webhook(
        self, credential_id: uuid.UUID, request: WebhookRequest
    ) -> WebhookReply:
        """Incoming calls and account-level call events."""
        credential = await self.db.get(ProviderCredential, credential_id)
        if credential is None or not self._is_phone(credential):
            raise NotFoundError("Unknown phone account")
        provider, event = await self._verified(credential, request)
        if event.incoming:
            return await self._incoming(credential, provider, event)
        if event.call_id and (event.status or event.answered_by or event.client_state):
            call = await self.db.scalar(
                select(PhoneCall).where(
                    PhoneCall.workspace_id == credential.workspace_id,
                    PhoneCall.provider == credential.provider,
                    PhoneCall.provider_call_id == event.call_id,
                )
            )
            if call is not None:
                await self.apply_event(call, event, provider)
        return WebhookReply()

    async def _incoming(
        self, credential: ProviderCredential, provider: TelephonyProvider, event: CallEvent
    ) -> WebhookReply:
        number = await self.db.scalar(
            select(PhoneNumber).where(
                PhoneNumber.credential_id == credential.id,
                PhoneNumber.number == (event.to_number or ""),
            )
        )
        agent = (
            await self.db.get(Agent, number.inbound_agent_id)
            if number is not None and number.inbound_enabled and number.inbound_agent_id
            else None
        )
        if number is None or agent is None:
            log.info("phone_call_declined", reason="no_agent", provider=credential.provider)
            return await provider.reject(event, UNAVAILABLE)
        workspace = await self.db.get(Workspace, credential.workspace_id)
        if workspace is None:
            raise NotFoundError("Unknown phone account")
        existing = (
            await self.db.scalar(
                select(PhoneCall).where(
                    PhoneCall.workspace_id == workspace.id,
                    PhoneCall.provider == credential.provider,
                    PhoneCall.provider_call_id == event.call_id,
                )
            )
            if event.call_id
            else None
        )
        call = existing or PhoneCall(
            id=uuid.uuid4(),
            workspace_id=workspace.id,
            phone_number_id=number.id,
            credential_id=credential.id,
            agent_id=agent.id,
            agent_version=agent.latest_version,
            provider=credential.provider,
            provider_call_id=event.call_id,
            direction="inbound",
            from_number=event.from_number or "unknown",
            to_number=number.number,
            status=CallStatus.RINGING.value,
            variables={"caller_number": event.from_number or ""},
        )
        if existing is None:
            self.db.add(call)
        await self.db.commit()
        if await self.slots.active(workspace.id) >= self.settings.voice_sessions_per_workspace:
            await self.finish(call, CallStatus.BUSY, error="All voice lines were in use")
            return await provider.reject(event, BUSY)
        try:
            await self.check_agent(workspace, agent, call.agent_version)
        except UnprocessableError as exc:
            await self.finish(call, CallStatus.FAILED, error=exc.detail)
            return await provider.reject(event, UNAVAILABLE)
        urls = await self.call_urls(call)
        try:
            reply = await provider.connect(event, urls.media)
        except (ProviderError, TelephonyError) as exc:
            await self.finish(call, CallStatus.FAILED, error=str(exc))
            raise UnprocessableError("Could not answer the call", code="answer_failed") from exc
        log.info("phone_call_incoming", call_id=str(call.id), provider=call.provider)
        return reply

    async def call_webhook(
        self, call_id: uuid.UUID, request: WebhookRequest, *, answer: bool
    ) -> WebhookReply:
        """An outbound call was answered (`answer`) or changed status."""
        call = await self.db.get(PhoneCall, call_id)
        if call is None or call.credential_id is None:
            raise NotFoundError("Unknown call")
        credential = await self.db.get(ProviderCredential, call.credential_id)
        if credential is None or credential.workspace_id != call.workspace_id:
            raise NotFoundError("Unknown call")
        provider, event = await self._verified(credential, request)
        if event.call_id and call.provider_call_id and event.call_id != call.provider_call_id:
            raise ForbiddenError("Webhook is for another call", code="call_mismatch")
        if not answer:
            await self.apply_event(call, event, provider)
            return WebhookReply()
        if CallStatus(call.status).final or await self._campaign_stopped(call):
            return await provider.reject(event, UNAVAILABLE)
        urls = await self.call_urls(call)
        return await provider.connect(event, urls.media)

    async def _campaign_stopped(self, call: PhoneCall) -> bool:
        if call.campaign_id is None:
            return False
        campaign = await self.db.get(Campaign, call.campaign_id)
        return campaign is None or campaign.status in ("canceled", "paused")

    # --- Status ------------------------------------------------------------

    async def apply_event(
        self, call: PhoneCall, event: CallEvent, provider: TelephonyProvider | None = None
    ) -> None:
        if provider is not None and not CallStatus(call.status).final:
            await self._machine_events(call, event, provider)
        if event.status is None or CallStatus(call.status).final:
            return
        if event.call_id and not call.provider_call_id:
            call.provider_call_id = event.call_id
        if event.status.final:
            await self.finish(
                call, event.status, error=event.error, duration=event.duration_seconds
            )
            return
        if event.status is CallStatus.IN_PROGRESS and call.answered_at is None:
            call.answered_at = datetime.now(UTC)
        call.status = event.status.value
        await self.db.commit()

    async def _machine_events(
        self, call: PhoneCall, event: CallEvent, provider: TelephonyProvider
    ) -> None:
        """Answering-machine results and the end of a left message."""
        call_id = call.provider_call_id or event.call_id
        if event.client_state == HANGUP_AFTER_SPEAK and call_id:
            await self._safe_hang_up(provider, call)
            return
        if event.answered_by is None:
            return
        call.answered_by = event.answered_by
        call.answered_at = call.answered_at or datetime.now(UTC)  # someone (or something) answered
        await self.db.commit()
        campaign = await self.db.get(Campaign, call.campaign_id) if call.campaign_id else None
        if event.answered_by != "machine" or campaign is None or not call_id:
            return
        log.info("phone_voicemail", call_id=str(call.id), action=campaign.voicemail_action)
        try:
            if campaign.voicemail_action == "hang_up":
                await provider.hang_up(call_id)
            elif campaign.voicemail_action == "leave_message":
                await provider.leave_message(call_id, campaign.voicemail_message)
        except (ProviderError, TelephonyError) as exc:
            log.warning("phone_voicemail_failed", call_id=str(call.id), error=str(exc))

    async def finish(
        self,
        call: PhoneCall,
        status: CallStatus,
        *,
        error: str | None = None,
        duration: int | None = None,
    ) -> None:
        """Records the end of a call (once) and settles its campaign contact."""
        if CallStatus(call.status).final:
            return
        now = datetime.now(UTC)
        if status is CallStatus.COMPLETED and call.answered_at is None:
            status = CallStatus.NO_ANSWER  # hung up before anyone answered
        call.status = status.value
        call.ended_at = now
        call.error = error[:500] if error else None
        if duration is None and call.answered_at is not None:
            duration = round((now - call.answered_at).total_seconds())
        call.duration_seconds = duration
        if duration and call.credential_id is not None:
            self.db.add(
                usage_event(
                    workspace_id=call.workspace_id,
                    kind="telephony",
                    source="phone",
                    provider=call.provider,
                    credential_id=call.credential_id,
                    agent_id=call.agent_id,
                    conversation_id=call.conversation_id,
                    seconds=duration,
                )
            )
        await emit(self.db, call.workspace_id, "call.ended", _call_data(call))
        await self.db.commit()
        PHONE_CALLS.add(1, {"direction": call.direction, "status": status.value})
        span_between(
            "phone.call",
            call.created_at,
            now,
            {
                "pv.direction": call.direction,
                "pv.status": status.value,
                "pv.provider": call.provider,
                "pv.duration_s": duration,
            },
        )
        log.info("phone_call_ended", call_id=str(call.id), status=status.value)
        if call.contact_id is not None:
            from app.telephony.campaigns import settle_contact

            await settle_contact(self.db, call)

    # --- Media stream ------------------------------------------------------

    async def run_media(self, websocket: WebSocket, token: str) -> None:
        """Runs a call: the provider's media WebSocket feeds the voice pipeline."""
        ticket = await self.tickets.redeem(token)
        call = await self.db.get(PhoneCall, ticket.call_id) if ticket else None
        if ticket is None or call is None or call.workspace_id != ticket.workspace_id:
            await websocket.close(code=4401)
            return
        credential = (
            await self.db.get(ProviderCredential, call.credential_id)
            if call.credential_id
            else None
        )
        if credential is None or CallStatus(call.status).final:
            await websocket.close(code=4401)
            return
        provider = self.provider_for(credential)
        limit = self.settings.voice_sessions_per_workspace
        if not await self.slots.acquire_slot(call.workspace_id, limit):
            await websocket.close(code=4429)
            await self._safe_hang_up(provider, call)
            await self.finish(call, CallStatus.BUSY, error="All voice lines were in use")
            return
        try:
            await self._run(websocket, call, provider)
        except Exception as exc:
            log.exception("phone_call_failed", call_id=str(call.id))
            await self._safe_hang_up(provider, call)
            await self.db.rollback()
            await self.db.refresh(call)
            await self.finish(call, CallStatus.FAILED, error=_reason(exc))
        finally:
            await self.slots.release_slot(call.workspace_id)
        await self.db.refresh(call)
        await self.finish(call, CallStatus.COMPLETED)

    async def _run(
        self, websocket: WebSocket, call: PhoneCall, provider: TelephonyProvider
    ) -> None:
        await websocket.accept()
        stream = await asyncio.wait_for(
            provider.accept_stream(websocket), STREAM_START_TIMEOUT_SECONDS
        )
        if stream.call_id and not call.provider_call_id:
            call.provider_call_id = stream.call_id
        conversation = await self._conversation(call)
        greeting = await self.db.scalar(
            select(ConversationMessage.content)
            .where(
                ConversationMessage.conversation_id == conversation.id,
                ConversationMessage.role == "assistant",
            )
            .order_by(ConversationMessage.created_at)
            .limit(1)
        )
        parts = await prepare_session(self.state, self.db, conversation, source="phone")
        call.conversation_id = conversation.id
        call.status = CallStatus.IN_PROGRESS.value
        call.answered_at = call.answered_at or datetime.now(UTC)
        await emit(self.db, call.workspace_id, "call.answered", _call_data(call))
        await self.db.commit()
        log.info("phone_call_connected", call_id=str(call.id), conversation_id=str(conversation.id))
        provider_call_id = call.provider_call_id

        async def hang_up() -> None:
            if provider_call_id:
                await provider.hang_up(provider_call_id)

        # Caller id shown to the person the call is transferred to: our number.
        own_number = call.to_number if call.direction == "inbound" else call.from_number

        async def transfer(number: str) -> None:
            if not provider_call_id:
                raise TelephonyError("The call has no provider id yet")
            await provider.transfer(provider_call_id, number, own_number)

        session = VoiceSession(
            websocket=websocket,
            conversation=conversation,
            greeting=greeting,
            services=parts.services,
            sessionmaker=self.state.sessionmaker,
            recordings=self.state.recordings,
            max_seconds=self.settings.voice_max_session_minutes * 60,
            tools=parts.tools,
            check_llm=parts.check_llm,
            knowledge=parts.knowledge,
            serializer=stream.serializer,
            audio_packet_bytes=stream.audio_packet_bytes,
            on_hangup=hang_up,
            on_transfer=transfer,
        )
        await session.run()
        if session.transferred_to:
            call.transferred_to = session.transferred_to
            await self.db.commit()

    async def _conversation(self, call: PhoneCall) -> Conversation:
        if call.conversation_id is not None:
            existing = await self.db.get(Conversation, call.conversation_id)
            if existing is not None:
                return existing
        agent = await self.db.get(Agent, call.agent_id) if call.agent_id else None
        workspace = await self.db.get(Workspace, call.workspace_id)
        if agent is None or workspace is None:
            raise NotFoundError("The agent for this call no longer exists")
        config = await AgentService(self.db).resolve_config(agent, call.agent_version)
        declared = {v.name for v in config.variables}
        overrides = {k: str(v) for k, v in call.variables.items() if k in declared}
        state = self.state
        service = ConversationService(
            self.db,
            state.sessionmaker,
            state.keyring,
            state.provider_http,
            state.redis,
            state.tools,
            state.knowledge,
        )
        return await service.start(
            workspace, agent, call.agent_version, overrides, None, SYSTEM, channel="phone"
        )

    async def _safe_hang_up(self, provider: TelephonyProvider, call: PhoneCall) -> None:
        if not call.provider_call_id:
            return
        try:
            await provider.hang_up(call.provider_call_id)
        except ProviderError:
            log.warning("hangup_failed", call_id=str(call.id))


def _call_data(call: PhoneCall) -> dict[str, Any]:
    def iso(value: datetime | None) -> str | None:
        return value.isoformat() if value else None

    return {
        "call_id": str(call.id),
        "direction": call.direction,
        "status": call.status,
        "from": call.from_number,
        "to": call.to_number,
        "agent_id": str(call.agent_id) if call.agent_id else None,
        "conversation_id": str(call.conversation_id) if call.conversation_id else None,
        "campaign_id": str(call.campaign_id) if call.campaign_id else None,
        "provider": call.provider,
        "answered_at": iso(call.answered_at),
        "ended_at": iso(call.ended_at),
        "duration_seconds": call.duration_seconds,
        "error": call.error,
        "answered_by": call.answered_by,
        "transferred_to": call.transferred_to,
    }


def _reason(exc: Exception) -> str:
    if isinstance(exc, TimeoutError):
        return "The phone provider did not start the audio stream"
    if isinstance(exc, VoiceConfigError | TelephonyError):
        return str(exc)
    detail = getattr(exc, "detail", None)
    return str(detail) if detail else "The call failed (" + type(exc).__name__ + ")"
