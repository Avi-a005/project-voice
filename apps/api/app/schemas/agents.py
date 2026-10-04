from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from app.agents.config import AgentConfig
from app.schemas.common import ApiModel, RequestModel
from app.workflows.graph import Workflow


class AgentTemplateOut(ApiModel):
    slug: str
    name: str
    description: str
    config: AgentConfig


class AgentCreate(RequestModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=300)
    template: str | None = Field(default=None, max_length=40)


class AgentUpdate(RequestModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=300)
    config: AgentConfig | None = None


class AgentOut(ApiModel):
    id: uuid.UUID
    name: str
    description: str
    config: AgentConfig
    latest_version: int | None
    has_unpublished_changes: bool
    created_at: datetime
    updated_at: datetime


class AgentSummary(ApiModel):
    id: uuid.UUID
    name: str
    description: str
    latest_version: int | None
    model: str | None
    updated_at: datetime


class PublishRequest(RequestModel):
    note: str = Field(default="", max_length=300)


class AgentVersionOut(ApiModel):
    version: int
    note: str
    created_by_user_id: uuid.UUID | None
    created_at: datetime
    config: AgentConfig


class PromptPreviewRequest(RequestModel):
    version: int | None = Field(default=None, description="Published version; omit for the draft")
    variables: dict[str, str] = Field(default_factory=dict)


class PromptPreviewOut(ApiModel):
    system_prompt: str
    first_message: str
    variables: dict[str, str]
    undefined_variables: list[str]
    warnings: list[str]


class ConversationCreate(RequestModel):
    version: int | None = Field(default=None, description="Published version; omit for the draft")
    variables: dict[str, str] = Field(default_factory=dict)


class MessageOut(ApiModel):
    id: uuid.UUID
    role: Literal["user", "assistant"]
    content: str
    metrics: dict[str, Any]
    created_at: datetime


class ConversationOut(ApiModel):
    id: uuid.UUID
    agent_id: uuid.UUID
    agent_version: int | None
    channel: str
    variables: dict[str, Any]
    model: str | None
    created_at: datetime
    ended_at: datetime | None = None
    # Workflow conversations: current node, collected variables, trace, ended.
    workflow_state: dict[str, Any] | None = None
    has_recording: bool = False  # voice and phone calls with recording on
    messages: list[MessageOut]


class ConversationSummary(ApiModel):
    id: uuid.UUID
    agent_version: int | None
    channel: str
    created_at: datetime
    message_count: int
    preview: str


class MessageCreate(RequestModel):
    content: str = Field(min_length=1, max_length=4000)


class WorkflowValidateRequest(RequestModel):
    # Omit to check the saved draft.
    workflow: Workflow | None = None


class WorkflowIssueOut(ApiModel):
    level: Literal["error", "warning"]
    message: str
    node_id: str | None = None
    edge_id: str | None = None


class WorkflowNodeStatsOut(ApiModel):
    node_id: str
    reached: int = Field(description="Conversations that entered this step")
    entries: int = Field(description="Every entry, including coming back to the step")
    stopped_here: int = Field(description="Conversations that stopped at this step without ending")
    ended_here: int
    errors: int
    tool_failures: int


class WorkflowEdgeStatsOut(ApiModel):
    edge_id: str
    taken: int


class WorkflowErrorOut(ApiModel):
    message: str
    count: int


class WorkflowInsightsOut(ApiModel):
    days: int
    conversations: int
    ended: int
    nodes: list[WorkflowNodeStatsOut]
    edges: list[WorkflowEdgeStatsOut]
    errors: list[WorkflowErrorOut]
