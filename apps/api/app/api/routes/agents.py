from __future__ import annotations

import uuid
from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from app.agents.config import AgentConfig
from app.agents.templates import TEMPLATES
from app.api.deps import AdminCtx, DbDep, MemberCtx, ViewerCtx
from app.models import Agent, AgentVersion
from app.schemas.agents import (
    AgentCreate,
    AgentOut,
    AgentSummary,
    AgentTemplateOut,
    AgentUpdate,
    AgentVersionOut,
    PromptPreviewOut,
    PromptPreviewRequest,
    PublishRequest,
    WorkflowEdgeStatsOut,
    WorkflowErrorOut,
    WorkflowInsightsOut,
    WorkflowIssueOut,
    WorkflowNodeStatsOut,
    WorkflowValidateRequest,
)
from app.services.agents import AgentService, config_of
from app.workflows.insights import workflow_insights

router = APIRouter(tags=["agents"])


async def _out(service: AgentService, agent: Agent) -> AgentOut:
    return AgentOut(
        id=agent.id,
        name=agent.name,
        description=agent.description,
        config=config_of(agent),
        latest_version=agent.latest_version,
        has_unpublished_changes=await service.has_unpublished_changes(agent),
        created_at=agent.created_at,
        updated_at=agent.updated_at,
    )


def _version_out(version: AgentVersion) -> AgentVersionOut:
    return AgentVersionOut(
        version=version.version,
        note=version.note,
        created_by_user_id=version.created_by_user_id,
        created_at=version.created_at,
        config=AgentConfig.model_validate(version.config),
    )


@router.get("/agent-templates", summary="Starter templates for new agents")
async def list_templates(_ctx: ViewerCtx) -> list[AgentTemplateOut]:
    return [
        AgentTemplateOut(slug=t.slug, name=t.name, description=t.description, config=t.config)
        for t in TEMPLATES.values()
    ]


@router.get("/agents", summary="List agents")
async def list_agents(ctx: ViewerCtx, db: DbDep) -> list[AgentSummary]:
    return [
        AgentSummary(
            id=a.id,
            name=a.name,
            description=a.description,
            latest_version=a.latest_version,
            model=config_of(a).llm.model,
            updated_at=a.updated_at,
        )
        for a in await AgentService(db).list_all(ctx.workspace)
    ]


@router.post("/agents", status_code=status.HTTP_201_CREATED, summary="Create an agent")
async def create_agent(body: AgentCreate, ctx: MemberCtx, db: DbDep) -> AgentOut:
    service = AgentService(db)
    user_id = ctx.principal.user.id if ctx.principal.user else None
    return await _out(service, await service.create(ctx.workspace, body, user_id, ctx.actor))


@router.get("/agents/{agent_id}", summary="Get an agent (draft configuration)")
async def get_agent(agent_id: uuid.UUID, ctx: ViewerCtx, db: DbDep) -> AgentOut:
    service = AgentService(db)
    return await _out(service, await service.get(ctx.workspace, agent_id))


@router.patch("/agents/{agent_id}", summary="Update the draft")
async def update_agent(
    agent_id: uuid.UUID, body: AgentUpdate, ctx: MemberCtx, db: DbDep
) -> AgentOut:
    service = AgentService(db)
    return await _out(service, await service.update(ctx.workspace, agent_id, body, ctx.actor))


@router.delete(
    "/agents/{agent_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete an agent"
)
async def delete_agent(agent_id: uuid.UUID, ctx: AdminCtx, db: DbDep) -> Response:
    await AgentService(db).delete(ctx.workspace, agent_id, ctx.actor)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/agents/{agent_id}/publish",
    status_code=status.HTTP_201_CREATED,
    summary="Publish the draft as a new immutable version",
)
async def publish_agent(
    agent_id: uuid.UUID, body: PublishRequest, ctx: MemberCtx, db: DbDep
) -> AgentVersionOut:
    user_id = ctx.principal.user.id if ctx.principal.user else None
    version = await AgentService(db).publish(ctx.workspace, agent_id, body.note, user_id, ctx.actor)
    return _version_out(version)


@router.get("/agents/{agent_id}/versions", summary="List published versions")
async def list_versions(agent_id: uuid.UUID, ctx: ViewerCtx, db: DbDep) -> list[AgentVersionOut]:
    return [_version_out(v) for v in await AgentService(db).versions(ctx.workspace, agent_id)]


@router.post(
    "/agents/{agent_id}/versions/{version}/restore",
    summary="Copy a published version into the draft",
)
async def restore_version(agent_id: uuid.UUID, version: int, ctx: MemberCtx, db: DbDep) -> AgentOut:
    service = AgentService(db)
    return await _out(service, await service.restore(ctx.workspace, agent_id, version, ctx.actor))


@router.post("/agents/{agent_id}/workflow/validate", summary="Check a workflow graph for problems")
async def validate_agent_workflow(
    agent_id: uuid.UUID, body: WorkflowValidateRequest, ctx: ViewerCtx, db: DbDep
) -> list[WorkflowIssueOut]:
    service = AgentService(db)
    agent = await service.get(ctx.workspace, agent_id)
    config = config_of(agent)
    if body.workflow is not None:
        config = config.model_copy(update={"workflow": body.workflow})
    issues = await service.workflow_issues(ctx.workspace, config)
    return [
        WorkflowIssueOut(level=i.level, message=i.message, node_id=i.node_id, edge_id=i.edge_id)
        for i in issues
    ]


@router.get(
    "/agents/{agent_id}/workflow/insights",
    summary="How recent conversations moved through the workflow",
)
async def get_workflow_insights(
    agent_id: uuid.UUID,
    ctx: ViewerCtx,
    db: DbDep,
    days: Annotated[int, Query(ge=1, le=90)] = 30,
    version: Annotated[int | None, Query(ge=1)] = None,
) -> WorkflowInsightsOut:
    agent = await AgentService(db).get(ctx.workspace, agent_id)
    insights = await workflow_insights(db, agent.id, days, version)
    return WorkflowInsightsOut(
        days=days,
        conversations=insights.conversations,
        ended=insights.ended,
        nodes=[
            WorkflowNodeStatsOut(node_id=node_id, **asdict(stats))
            for node_id, stats in sorted(insights.nodes.items())
        ],
        edges=[WorkflowEdgeStatsOut(edge_id=e, taken=n) for e, n in insights.edges.most_common()],
        errors=[WorkflowErrorOut(message=m, count=n) for m, n in insights.errors.most_common(20)],
    )


@router.post(
    "/agents/{agent_id}/prompt-preview", summary="Show the exact prompt the model receives"
)
async def preview_prompt(
    agent_id: uuid.UUID, body: PromptPreviewRequest, ctx: ViewerCtx, db: DbDep
) -> PromptPreviewOut:
    service = AgentService(db)
    agent = await service.get(ctx.workspace, agent_id)
    config = await service.resolve_config(agent, body.version)
    compiled = service.preview_config(agent, config, body.variables)
    return PromptPreviewOut(
        system_prompt=compiled.system_prompt,
        first_message=compiled.first_message,
        variables=compiled.variables,
        undefined_variables=compiled.undefined_variables,
        warnings=compiled.warnings,
    )
