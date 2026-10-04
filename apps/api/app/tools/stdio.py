"""Local (stdio) MCP servers allowed by the operator.

Workspaces can never choose a command to run. The operator lists the servers
that may be started in a JSON file (`MCP_STDIO_CONFIG`); workspace admins can only
pick one of those names. Example::

    {
      "servers": {
        "time": {
          "command": "uvx",
          "args": ["mcp-server-time"],
          "env": {"TZ": "UTC"},
          "description": "Current time and time zone conversion"
        }
      }
    }

Processes run as the API user with a minimal environment (only variables the
MCP SDK considers safe, plus `env`), so platform secrets are not inherited.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

NAME = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")


@dataclass(frozen=True, slots=True)
class StdioServer:
    name: str
    command: str
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    cwd: str | None = None
    description: str = ""


def load_stdio_servers(path: str | None) -> dict[str, StdioServer]:
    """Parses the operator file. Raises ValueError with a clear message (startup fails)."""
    if not path:
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError("MCP_STDIO_CONFIG cannot be read: " + str(exc)) from exc
    except ValueError as exc:
        raise ValueError("MCP_STDIO_CONFIG is not valid JSON: " + str(exc)) from exc
    servers = data.get("servers") if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        raise ValueError('MCP_STDIO_CONFIG must contain an object "servers"')
    loaded: dict[str, StdioServer] = {}
    for name, spec in servers.items():
        if not NAME.match(name):
            raise ValueError("MCP_STDIO_CONFIG: invalid server name " + repr(name))
        if not isinstance(spec, dict) or not isinstance(spec.get("command"), str):
            raise ValueError("MCP_STDIO_CONFIG: server " + name + " needs a command")
        args = spec.get("args", [])
        env = spec.get("env", {})
        if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
            raise ValueError("MCP_STDIO_CONFIG: args of " + name + " must be strings")
        if not isinstance(env, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in env.items()
        ):
            raise ValueError("MCP_STDIO_CONFIG: env of " + name + " must map strings to strings")
        loaded[name] = StdioServer(
            name=name,
            command=spec["command"],
            args=list(args),
            env=dict(env),
            cwd=spec.get("cwd") if isinstance(spec.get("cwd"), str) else None,
            description=str(spec.get("description", ""))[:300],
        )
    return loaded
