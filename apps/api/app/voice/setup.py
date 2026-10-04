"""Everything a live voice conversation needs besides its transport: the
speech/model services, tools, knowledge and the workflow step checker.

Shared by browser voice sessions and phone calls.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.config import AgentConfig
from app.core.config import Settings
from app.core.egress import EgressPolicy
from app.knowledge.runtime import KnowledgeRuntime
from app.models import Conversation
from app.providers.interfaces import LLMProvider
from app.repositories.credentials import CredentialRepository
from app.services.credentials import CredentialService
from app.tools.runtime import ToolRuntime, load_runtime
from app.voice.services import VoiceServices, build_services


def voice_policy(settings: Settings) -> EgressPolicy:
    return EgressPolicy(allow_private=settings.allow_private_provider_urls)


@dataclass(slots=True)
class SessionParts:
    services: VoiceServices
    tools: ToolRuntime | None
    knowledge: KnowledgeRuntime | None
    check_llm: LLMProvider | None


async def prepare_session(
    state: Any, db: AsyncSession, conversation: Conversation, *, source: str
) -> SessionParts:
    """Raises VoiceConfigError when the agent cannot run as a voice agent."""
    workspace_id = conversation.workspace_id
    config = AgentConfig.model_validate(conversation.config_snapshot)
    services = await build_services(
        db, state.keyring, state.provider_http, voice_policy(state.settings), workspace_id, config
    )
    check_llm = None
    if config.workflow.enabled and config.workflow.check_steps and config.llm.credential_id:
        credential = await CredentialRepository(db).get_in_workspace(
            workspace_id, config.llm.credential_id
        )
        if credential is not None:
            check_llm = CredentialService(db, state.keyring, state.provider_http).llm_for(
                credential
            )
    knowledge = await KnowledgeRuntime.load(
        state.knowledge,
        db,
        workspace_id,
        config.knowledge,
        source=source,
        conversation_id=conversation.id,
    )
    tools = await load_runtime(
        state.tools, db, workspace_id, config.tools, source=source, conversation_id=conversation.id
    )
    return SessionParts(services, tools, knowledge, check_llm)
