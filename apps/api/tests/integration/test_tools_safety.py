"""Tool confirmation (the caller agrees before an action) and destination allowlists."""

from __future__ import annotations

from typing import Any

from httpx import AsyncClient

from tests.integration.conftest import RegisterFn
from tests.integration.test_tools import (  # noqa: F401 (upstreams is an autouse fixture)
    UPSTREAM,
    _agent_with_tool,
    create_http_tool,
    parse_sse,
    upstreams,
)


async def _say(client: AsyncClient, conversation_id: str, text: str) -> list[dict[str, Any]]:
    response = await client.post(
        "/v1/conversations/" + conversation_id + "/messages", json={"content": text}
    )
    assert response.status_code == 200, response.text
    return [data for kind, data in parse_sse(response.text) if kind == "tool_result"]


async def test_confirmation_needs_a_later_caller_turn(
    client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    tool = await create_http_tool(
        client,
        http={
            "method": "GET",
            "url": "https://api.example.com/orders/{order_id}",
            "parameters": {
                "type": "object",
                "properties": {"order_id": {"type": "string"}},
                "required": ["order_id"],
            },
            "confirm": True,
        },
    )
    assert tool["config"]["confirm"] is True
    agent = await _agent_with_tool(client, tool["id"])
    conversation = (await client.post(f"/v1/agents/{agent['id']}/conversations", json={})).json()

    # The model claims the caller agreed in the same turn it asks: refused, nothing sent.
    first = await _say(
        client, conversation["id"], 'TOOL lookup_order {"order_id": "A1", "confirmed": true}'
    )
    assert first[0]["status"] == "needs_confirmation"
    assert UPSTREAM == []

    # Next caller turn ("yes"): the same call goes through, without the flag.
    second = await _say(
        client, conversation["id"], 'TOOL lookup_order {"order_id": "A1", "confirmed": true}'
    )
    assert second[0]["status"] == "ok"
    assert [r.url.path for r in UPSTREAM] == ["/orders/A1"]
    assert "confirmed" not in str(UPSTREAM[0].url)

    # Different arguments need their own agreement.
    third = await _say(
        client, conversation["id"], 'TOOL lookup_order {"order_id": "B2", "confirmed": true}'
    )
    assert third[0]["status"] == "needs_confirmation"

    # Admin test calls skip the confirmation.
    tested = await client.post(
        f"/v1/tools/{tool['id']}/test", json={"arguments": {"order_id": "C3"}}
    )
    assert tested.json()["status"] == "ok"


async def test_workspace_tool_destination_allowlist(
    client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    bad = await client.patch("/v1/workspace", json={"tool_allowed_hosts": ["not a host"]})
    assert bad.status_code == 422
    restricted = await client.patch(
        "/v1/workspace", json={"tool_allowed_hosts": ["*.Example.org", "crm.example.net"]}
    )
    assert restricted.json()["tool_allowed_hosts"] == ["*.example.org", "crm.example.net"]

    tool = await create_http_tool(client)
    tested = (
        await client.post(f"/v1/tools/{tool['id']}/test", json={"arguments": {"order_id": "A1"}})
    ).json()
    assert tested["status"] == "blocked"
    assert "allowed tool destinations" in tested["error"]
    assert UPSTREAM == []

    await client.patch("/v1/workspace", json={"tool_allowed_hosts": ["*.example.com"]})
    allowed = (
        await client.post(f"/v1/tools/{tool['id']}/test", json={"arguments": {"order_id": "A1"}})
    ).json()
    assert allowed["status"] == "ok"
    actions = [e["action"] for e in (await client.get("/v1/audit-logs")).json()["items"]]
    assert "workspace.tool_hosts_changed" in actions
