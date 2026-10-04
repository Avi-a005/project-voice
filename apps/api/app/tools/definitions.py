"""Tool definitions and their validation.

An HTTP tool describes one endpoint. The model fills in `parameters` (a JSON
Schema object); `{name}` placeholders in the URL path take those values, and the
remaining arguments go to the query string (GET, DELETE) or the JSON body.

An MCP server is described by its URL; the tools it offers are discovered from
the server and only the ones an admin enabled are shown to the model.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Literal

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.egress import EgressError, parse_destination

TOOL_NAME = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
HEADER_NAME = re.compile(r"^[A-Za-z0-9!#$%&'*+.^_`|~-]{1,64}$")
PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]{0,63})\}")
FUNCTION_NAME = re.compile(r"[^A-Za-z0-9_-]")
# Set by the platform or the HTTP stack; a tool may not override them.
RESERVED_HEADERS = frozenset(
    {
        "host",
        "content-length",
        "transfer-encoding",
        "connection",
        "keep-alive",
        "upgrade",
        "te",
        "trailer",
        "proxy-authorization",
        "proxy-connection",
        "cookie",
    }
)
MAX_SCHEMA_BYTES = 16_384
MAX_HEADERS = 20
MAX_FUNCTION_NAME = 64
EMPTY_SCHEMA: dict[str, Any] = {"type": "object", "properties": {}}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def validate_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Arguments are always a JSON object described by a JSON Schema."""
    if len(json.dumps(schema)) > MAX_SCHEMA_BYTES:
        raise ValueError("parameters schema is too large")
    if schema.get("type") != "object":
        raise ValueError('parameters must be a JSON Schema with "type": "object"')
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise ValueError("invalid JSON Schema: " + exc.message) from exc
    properties = schema.get("properties", {})
    if not isinstance(properties, dict):
        raise ValueError("parameters.properties must be an object")
    for name in properties:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", name):
            raise ValueError("parameter names must be letters, digits and _ : " + name)
    return schema


def validate_headers(headers: dict[str, str]) -> dict[str, str]:
    if len(headers) > MAX_HEADERS:
        raise ValueError("too many headers")
    seen: set[str] = set()
    for name, value in headers.items():
        lower = name.lower()
        if not HEADER_NAME.match(name):
            raise ValueError("invalid header name: " + name)
        if lower in RESERVED_HEADERS:
            raise ValueError("header is managed by the platform: " + name)
        if lower in seen:
            raise ValueError("duplicate header: " + name)
        if "\r" in value or "\n" in value or len(value) > 4096:
            raise ValueError("invalid value for header " + name)
        seen.add(lower)
    return headers


def url_placeholders(url: str) -> list[str]:
    return PLACEHOLDER.findall(url)


def validate_tool_url(url: str, *, templated: bool) -> str:
    """Placeholders are only allowed in the path, so the model can never
    choose the scheme, host, port, query string or fragment of a request."""
    if len(url) > 2000:
        raise ValueError("URL is too long")
    if not templated and PLACEHOLDER.search(url):
        raise ValueError("this URL cannot contain {placeholders}")
    scheme, sep, rest = url.partition("://")
    authority, _, tail = (rest if sep else url).partition("/")
    outside_path = scheme + authority + "".join(re.split(r"[?#]", tail, maxsplit=1)[1:])
    if "{" in outside_path or "}" in outside_path:
        raise ValueError("placeholders are only allowed in the URL path")
    concrete = PLACEHOLDER.sub("x", url)
    if "{" in concrete or "}" in concrete:
        raise ValueError("unbalanced braces in URL")
    try:
        parse_destination(concrete)
    except EgressError as exc:
        raise ValueError(str(exc)) from exc
    return url


class HttpToolConfig(_Strict):
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = "GET"
    url: str
    headers: dict[str, str] = Field(default_factory=dict)
    parameters: dict[str, Any] = Field(default_factory=lambda: dict(EMPTY_SCHEMA))
    timeout_secs: float = Field(default=10, ge=1, le=30)
    # The caller must agree in the conversation before the request is sent.
    confirm: bool = False

    @field_validator("url")
    @classmethod
    def _url(cls, value: str) -> str:
        return validate_tool_url(value, templated=True)

    @field_validator("headers")
    @classmethod
    def _headers(cls, value: dict[str, str]) -> dict[str, str]:
        return validate_headers(value)

    @field_validator("parameters")
    @classmethod
    def _parameters(cls, value: dict[str, Any]) -> dict[str, Any]:
        return validate_schema(value)

    @model_validator(mode="after")
    def _placeholders_are_parameters(self) -> HttpToolConfig:
        properties = self.parameters.get("properties", {})
        required = set(self.parameters.get("required", []))
        for name in url_placeholders(self.url):
            if name not in properties:
                raise ValueError("URL placeholder {" + name + "} is not a parameter")
            if name not in required:
                raise ValueError("URL placeholder {" + name + "} must be a required parameter")
        return self


class McpToolInfo(_Strict):
    """A tool offered by an MCP server (as last discovered)."""

    name: str = Field(max_length=128)
    description: str = Field(default="", max_length=4000)
    input_schema: dict[str, Any] = Field(default_factory=lambda: dict(EMPTY_SCHEMA))


class McpOAuthConfig(_Strict):
    """Non-secret OAuth state of an MCP server. Tokens and the client secret are
    stored encrypted with the tool secrets, never here."""

    scopes: str = Field(default="", max_length=1000)
    issuer: str | None = Field(default=None, max_length=2000)
    authorization_endpoint: str | None = Field(default=None, max_length=2000)
    token_endpoint: str | None = Field(default=None, max_length=2000)
    client_id: str | None = Field(default=None, max_length=500)
    # Whether the client id came from dynamic registration (re-registered when stale).
    registered: bool = False
    connected: bool = False
    connected_at: str | None = None
    expires_at: float | None = None  # unix time of the access token expiry, if known


class McpServerConfig(_Strict):
    # http: a remote server over Streamable HTTP. stdio: a local server the
    # operator allowed in MCP_STDIO_CONFIG, referenced by name.
    transport: Literal["http", "stdio"] = "http"
    url: str | None = None
    server: str | None = Field(default=None, max_length=64)
    headers: dict[str, str] = Field(default_factory=dict)
    timeout_secs: float = Field(default=15, ge=1, le=30)
    oauth: McpOAuthConfig | None = None
    # Tools the server offered at the last discovery, and the subset the model may use.
    tools: list[McpToolInfo] = Field(default_factory=list, max_length=200)
    enabled_tools: list[str] = Field(default_factory=list, max_length=50)
    # Enabled tools that need the caller's agreement before each call.
    confirm_tools: list[str] = Field(default_factory=list, max_length=50)
    server_name: str | None = Field(default=None, max_length=200)

    @field_validator("url")
    @classmethod
    def _url(cls, value: str | None) -> str | None:
        return None if value is None else validate_tool_url(value, templated=False)

    @field_validator("headers")
    @classmethod
    def _headers(cls, value: dict[str, str]) -> dict[str, str]:
        return validate_headers(value)

    @model_validator(mode="after")
    def _transport_fields(self) -> McpServerConfig:
        if self.transport == "http":
            if not self.url:
                raise ValueError("an http MCP server needs a url")
            if self.server is not None:
                raise ValueError("`server` is only for stdio servers")
        else:
            if not self.server:
                raise ValueError("a stdio MCP server needs `server` (a name from MCP_STDIO_CONFIG)")
            if self.url is not None or self.headers or self.oauth is not None:
                raise ValueError("stdio servers take no url, headers or OAuth")
        return self

    @property
    def endpoint(self) -> str:
        """Identity of the server (discovered tools are kept while it stays the same)."""
        return self.url if self.transport == "http" and self.url else "stdio:" + str(self.server)


def function_name(prefix: str, remote: str | None = None) -> str:
    """Name the model sees. MCP tools are namespaced by their server's tool name;
    long names keep a short hash so they stay unique and within provider limits."""
    if remote is None:
        return prefix
    clean = FUNCTION_NAME.sub("_", remote)
    name = prefix + "__" + clean
    if len(name) <= MAX_FUNCTION_NAME:
        return name
    digest = hashlib.sha256(remote.encode()).hexdigest()[:6]
    return name[: MAX_FUNCTION_NAME - 7] + "_" + digest


def host_allowed(host: str | None, patterns: list[str]) -> bool:
    """Workspace destination allowlist: exact hosts or `*.example.com` (subdomains).
    An empty list allows every host the egress policy allows."""
    if not patterns:
        return True
    if not host:
        return False
    host = host.lower().rstrip(".")
    for pattern in patterns:
        pattern = pattern.lower().rstrip(".")
        if pattern.startswith("*."):
            if host.endswith(pattern[1:]) and host != pattern[2:]:
                return True
        elif host == pattern:
            return True
    return False


HOST_PATTERN = re.compile(
    r"^(\*\.)?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)*[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$"
)


def validate_host_patterns(patterns: list[str]) -> list[str]:
    cleaned = []
    for raw in patterns:
        pattern = raw.strip().lower().rstrip(".")
        if not HOST_PATTERN.match(pattern) or len(pattern) > 253:
            raise ValueError(f"'{raw}' is not a host name (use api.example.com or *.example.com)")
        cleaned.append(pattern)
    return sorted(set(cleaned))
