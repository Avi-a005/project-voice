from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from app.schemas.common import ApiModel, RequestModel
from app.tools.definitions import (
    TOOL_NAME,
    HttpToolConfig,
    validate_headers,
    validate_tool_url,
)


def _tool_name(value: str) -> str:
    if not TOOL_NAME.match(value):
        raise ValueError(
            "use 2-40 lowercase letters, digits and _ (start with a letter), e.g. lookup_order"
        )
    return value


class McpServerIn(RequestModel):
    transport: Literal["http", "stdio"] = "http"
    url: str | None = None
    # stdio: the name of an operator-configured server (GET /v1/tools/stdio-servers).
    server: str | None = Field(default=None, max_length=64)
    headers: dict[str, str] = Field(default_factory=dict)
    timeout_secs: float = Field(default=15, ge=1, le=30)
    # Names of discovered tools the model may call (must have been discovered).
    enabled_tools: list[str] = Field(default_factory=list, max_length=50)
    # Enabled tools that need the caller's agreement before each call.
    confirm_tools: list[str] = Field(default_factory=list, max_length=50)

    @field_validator("url")
    @classmethod
    def _url(cls, value: str | None) -> str | None:
        return None if value is None else validate_tool_url(value, templated=False)

    @field_validator("headers")
    @classmethod
    def _headers(cls, value: dict[str, str]) -> dict[str, str]:
        return validate_headers(value)

    @model_validator(mode="after")
    def _transport_fields(self) -> McpServerIn:
        if self.transport == "http" and not self.url:
            raise ValueError("an http MCP server needs a url")
        if self.transport == "stdio" and (not self.server or self.url or self.headers):
            raise ValueError("a stdio MCP server needs `server` and takes no url or headers")
        return self


class ToolCreate(RequestModel):
    kind: Literal["http", "mcp"]
    name: str
    description: str = Field(default="", max_length=1000)
    enabled: bool = True
    http: HttpToolConfig | None = None
    mcp: McpServerIn | None = None
    # Sent with every request but never returned by the API (e.g. Authorization).
    secret_headers: dict[str, str] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return _tool_name(value)

    @field_validator("secret_headers")
    @classmethod
    def _secret_headers(cls, value: dict[str, str]) -> dict[str, str]:
        return validate_headers(value)

    @model_validator(mode="after")
    def _matching_config(self) -> ToolCreate:
        if self.kind == "http":
            if self.http is None or self.mcp is not None:
                raise ValueError("an http tool needs `http` settings (and no `mcp`)")
            if not self.description:
                raise ValueError("describe what the tool does; the model reads it")
        elif self.mcp is None or self.http is not None:
            raise ValueError("an mcp tool needs `mcp` settings (and no `http`)")
        return self


class ToolUpdate(RequestModel):
    name: str | None = None
    description: str | None = Field(default=None, max_length=1000)
    enabled: bool | None = None
    http: HttpToolConfig | None = None
    mcp: McpServerIn | None = None
    # A value sets or replaces that header; null removes it; omitted ones are kept.
    secret_headers: dict[str, str | None] | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: str | None) -> str | None:
        return None if value is None else _tool_name(value)

    @field_validator("secret_headers")
    @classmethod
    def _secret_headers(cls, value: dict[str, str | None] | None) -> dict[str, str | None] | None:
        if value is not None:
            validate_headers({k: v or "" for k, v in value.items()})
        return value


class ToolFunctionOut(ApiModel):
    name: str
    description: str
    parameters: dict[str, Any]


class ToolOut(ApiModel):
    id: uuid.UUID
    kind: str
    name: str
    description: str
    enabled: bool
    config: dict[str, Any]
    secret_header_names: list[str]
    # What the model sees (for MCP: the enabled tools, namespaced).
    functions: list[ToolFunctionOut]
    created_at: datetime
    updated_at: datetime


class ToolTestRequest(RequestModel):
    # MCP servers: which function to call (as listed in `functions`).
    function: str | None = Field(default=None, max_length=64)
    arguments: dict[str, Any] = Field(default_factory=dict)


class ToolTestResult(ApiModel):
    function: str
    status: str
    content: str
    http_status: int | None
    error: str | None
    duration_ms: int
    execution_id: uuid.UUID | None


class ToolExecutionOut(ApiModel):
    id: uuid.UUID
    tool_id: uuid.UUID | None
    conversation_id: uuid.UUID | None
    function_name: str
    source: str
    arguments: dict[str, Any]
    status: str
    http_status: int | None
    duration_ms: int
    result: str
    error: str | None
    created_at: datetime


class StdioServerOut(ApiModel):
    name: str
    description: str


class OAuthStartRequest(RequestModel):
    # Only needed when the authorization server does not support dynamic registration.
    client_id: str | None = Field(default=None, max_length=500)
    client_secret: str | None = Field(default=None, max_length=2000)
    scopes: str | None = Field(default=None, max_length=1000)


class OAuthStartOut(ApiModel):
    authorization_url: str
    redirect_uri: str
