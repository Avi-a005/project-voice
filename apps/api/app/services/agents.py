"""Agents: draft editing, immutable published versions and prompt previews."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.config import AgentConfig
from app.agents.prompt import CompiledPrompt, compile_prompt
from app.agents.templates import TEMPLATES
from app.core.errors import NotFoundError, UnprocessableError
from app.models import Agent, AgentVersion, KnowledgeBase, Tool, Workspace
from app.providers.catalog import get_spec
from app.providers.interfaces import ProviderKind
from app.repositories.credentials import CredentialRepository
from app.schemas.agents import AgentCreate, AgentUpdate
from app.services import audit
from app.services.audit import Actor
from app.tools.runtime import bind
from app.workflows.validation import Issue, has_errors, validate_workflow


def config_of(agent: Agent) -> AgentConfig:
    return AgentConfig.model_validate(agent.draft_config)


def dump(config: AgentConfig) -> dict[str, object]:
    return config.model_dump(mode="json")


class AgentService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.credentials = CredentialRepository(db)

    async def list_all(self, workspace: Workspace) -> list[Agent]:
        result = await self.db.execute(
            select(Agent)
            .where(Agent.workspace_id == workspace.id)
            .order_by(Agent.updated_at.desc())
        )
        return list(result.scalars())

    async def get(self, workspace: Workspace, agent_id: uuid.UUID) -> Agent:
        result = await self.db.execute(
            select(Agent).where(Agent.id == agent_id, Agent.workspace_id == workspace.id)
        )
        agent = result.scalar_one_or_none()
        if agent is None:
            raise NotFoundError("Agent not found")
        return agent

    async def create(
        self, workspace: Workspace, req: AgentCreate, user_id: uuid.UUID | None, actor: Actor
    ) -> Agent:
        if req.template is not None:
            template = TEMPLATES.get(req.template)
            if template is None:
                raise UnprocessableError(
                    "Unknown template: " + req.template, code="unknown_template"
                )
            config = template.config.model_copy(deep=True)
        else:
            config = AgentConfig()
        agent = Agent(
            id=uuid.uuid4(),
            workspace_id=workspace.id,
            name=req.name,
            description=req.description,
            draft_config=dump(config),
            created_by_user_id=user_id,
        )
        self.db.add(agent)
        audit.record(
            self.db,
            actor,
            "agent.created",
            workspace_id=workspace.id,
            target_type="agent",
            target_id=agent.id,
            details={"name": req.name, "template": req.template},
        )
        await self.db.commit()
        await self.db.refresh(agent)
        return agent

    async def update(
        self, workspace: Workspace, agent_id: uuid.UUID, req: AgentUpdate, actor: Actor
    ) -> Agent:
        agent = await self.get(workspace, agent_id)
        changed: list[str] = []
        if req.name is not None and req.name != agent.name:
            agent.name = req.name
            changed.append("name")
        if req.description is not None and req.description != agent.description:
            agent.description = req.description
            changed.append("description")
        if req.config is not None:
            await self._check_references(workspace, req.config)
            new = dump(req.config)
            if new != agent.draft_config:
                agent.draft_config = new
                changed.append("config")
        if changed:
            agent.updated_at = datetime.now(UTC)
            audit.record(
                self.db,
                actor,
                "agent.updated",
                workspace_id=workspace.id,
                target_type="agent",
                target_id=agent.id,
                details={"changes": changed},
            )
            await self.db.commit()
            await self.db.refresh(agent)
        return agent

    async def delete(self, workspace: Workspace, agent_id: uuid.UUID, actor: Actor) -> None:
        agent = await self.get(workspace, agent_id)
        audit.record(
            self.db,
            actor,
            "agent.deleted",
            workspace_id=workspace.id,
            target_type="agent",
            target_id=agent.id,
            details={"name": agent.name},
        )
        await self.db.delete(agent)
        await self.db.commit()

    # --- Versions ---------------------------------------------------------

    async def publish(
        self,
        workspace: Workspace,
        agent_id: uuid.UUID,
        note: str,
        user_id: uuid.UUID | None,
        actor: Actor,
    ) -> AgentVersion:
        agent = await self.get(workspace, agent_id)
        config = config_of(agent)
        problems: list[str] = []
        if config.llm.credential_id is None or not config.llm.model:
            problems.append("Choose a language model before publishing.")
        compiled = self.preview_config(agent, config, {})
        if compiled.undefined_variables:
            names = ", ".join(compiled.undefined_variables)
            problems.append("Undefined variables: " + names + ". Define them or remove them.")
        if config.workflow.enabled and has_errors(await self.workflow_issues(workspace, config)):
            problems.append("Fix the workflow errors before publishing.")
        if problems:
            raise UnprocessableError(" ".join(problems), code="agent_not_publishable")
        await self._check_references(workspace, config)

        version = AgentVersion(
            id=uuid.uuid4(),
            agent_id=agent.id,
            version=(agent.latest_version or 0) + 1,
            config=dump(config),
            note=note,
            created_by_user_id=user_id,
        )
        self.db.add(version)
        agent.latest_version = version.version
        audit.record(
            self.db,
            actor,
            "agent.published",
            workspace_id=workspace.id,
            target_type="agent",
            target_id=agent.id,
            details={"version": version.version},
        )
        await self.db.commit()
        await self.db.refresh(version)
        return version

    async def versions(self, workspace: Workspace, agent_id: uuid.UUID) -> list[AgentVersion]:
        agent = await self.get(workspace, agent_id)
        result = await self.db.execute(
            select(AgentVersion)
            .where(AgentVersion.agent_id == agent.id)
            .order_by(AgentVersion.version.desc())
        )
        return list(result.scalars())

    async def get_version(self, agent: Agent, version: int) -> AgentVersion:
        result = await self.db.execute(
            select(AgentVersion).where(
                AgentVersion.agent_id == agent.id, AgentVersion.version == version
            )
        )
        found = result.scalar_one_or_none()
        if found is None:
            raise NotFoundError("Version not found")
        return found

    async def restore(
        self, workspace: Workspace, agent_id: uuid.UUID, version: int, actor: Actor
    ) -> Agent:
        agent = await self.get(workspace, agent_id)
        snapshot = await self.get_version(agent, version)
        agent.draft_config = dict(snapshot.config)
        agent.updated_at = datetime.now(UTC)
        audit.record(
            self.db,
            actor,
            "agent.restored",
            workspace_id=workspace.id,
            target_type="agent",
            target_id=agent.id,
            details={"version": version},
        )
        await self.db.commit()
        await self.db.refresh(agent)
        return agent

    async def has_unpublished_changes(self, agent: Agent) -> bool:
        if agent.latest_version is None:
            return True
        latest = await self.get_version(agent, agent.latest_version)
        return latest.config != agent.draft_config

    # --- Prompts ----------------------------------------------------------

    async def resolve_config(self, agent: Agent, version: int | None) -> AgentConfig:
        if version is None:
            return config_of(agent)
        return AgentConfig.model_validate((await self.get_version(agent, version)).config)

    def preview_config(
        self, agent: Agent, config: AgentConfig, overrides: dict[str, str]
    ) -> CompiledPrompt:
        declared = {v.name for v in config.variables}
        unknown = sorted(set(overrides) - declared)
        if unknown:
            raise UnprocessableError(
                "Unknown variables: " + ", ".join(unknown), code="unknown_variables"
            )
        return compile_prompt(
            config, agent_name=agent.name, now=datetime.now(UTC), overrides=overrides
        )

    async def workflow_issues(self, workspace: Workspace, config: AgentConfig) -> list[Issue]:
        functions: dict[uuid.UUID, set[str]] = {}
        if config.tools:
            rows = await self.db.execute(
                select(Tool).where(Tool.workspace_id == workspace.id, Tool.id.in_(config.tools))
            )
            for tool in rows.scalars():
                functions[tool.id] = {f.function for f in bind(tool, {})}
        return validate_workflow(
            config.workflow,
            agent_tools=set(functions),
            tool_functions=functions,
            agent_variables={v.name for v in config.variables},
            has_knowledge=bool(config.knowledge.base_ids),
        )

    async def _check_references(self, workspace: Workspace, config: AgentConfig) -> None:
        if config.knowledge.base_ids:
            found_bases = set(
                (
                    await self.db.execute(
                        select(KnowledgeBase.id).where(
                            KnowledgeBase.workspace_id == workspace.id,
                            KnowledgeBase.id.in_(config.knowledge.base_ids),
                        )
                    )
                ).scalars()
            )
            if set(config.knowledge.base_ids) - found_bases:
                raise UnprocessableError(
                    "A selected knowledge base does not exist", code="knowledge_base_not_found"
                )
        if config.tools:
            found = set(
                (
                    await self.db.execute(
                        select(Tool.id).where(
                            Tool.workspace_id == workspace.id, Tool.id.in_(config.tools)
                        )
                    )
                ).scalars()
            )
            if set(config.tools) - found:
                raise UnprocessableError("A selected tool does not exist", code="tool_not_found")
        for kind, credential_id in (
            (ProviderKind.LLM, config.llm.credential_id),
            (ProviderKind.TTS, config.voice.credential_id),
            (ProviderKind.STT, config.stt.credential_id),
        ):
            if credential_id is None:
                continue
            credential = await self.credentials.get_in_workspace(workspace.id, credential_id)
            spec = get_spec(credential.provider) if credential else None
            if credential is None or spec is None:
                raise UnprocessableError(
                    "The selected " + kind.value.upper() + " credential does not exist",
                    code="credential_not_found",
                )
            if kind not in spec.kinds:
                raise UnprocessableError(
                    spec.name + " cannot be used as " + kind.value.upper(),
                    code="capability_unsupported",
                )
