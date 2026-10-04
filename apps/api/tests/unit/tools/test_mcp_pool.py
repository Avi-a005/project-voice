import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest

from app.tools.mcp_pool import McpConnection, McpConnectionClosedError


class FakeSession:
    def __init__(self, log: list[str]) -> None:
        self.log = log

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        self.log.append("call:" + name)
        if name == "slow":
            await asyncio.sleep(5)
        if name == "crash":
            raise RuntimeError("connection lost")
        return {"name": name, "arguments": arguments}


def opener(log: list[str]):  # type: ignore[no-untyped-def]
    @asynccontextmanager
    async def open_session() -> AsyncIterator[FakeSession]:
        log.append("open")
        try:
            yield FakeSession(log)
        finally:
            log.append("close")

    return open_session


async def test_calls_share_one_session_until_closed() -> None:
    log: list[str] = []
    connection = McpConnection(opener(log))  # type: ignore[arg-type]
    first = await connection.call("a", {"x": 1}, 2)
    second = await connection.call("b", {}, 2)
    assert first == {"name": "a", "arguments": {"x": 1}}
    assert second["name"] == "b"
    assert log == ["open", "call:a", "call:b"]
    await connection.aclose()
    assert log[-1] == "close"
    assert not connection.alive


async def test_timeout_closes_the_session_and_the_next_call_reconnects() -> None:
    log: list[str] = []
    connection = McpConnection(opener(log))  # type: ignore[arg-type]
    with pytest.raises(TimeoutError):
        await connection.call("slow", {}, 0.2)
    assert not connection.alive
    assert (await connection.call("a", {}, 2))["name"] == "a"
    assert log.count("open") == 2
    await connection.aclose()


async def test_a_broken_session_fails_the_call_and_reconnects() -> None:
    log: list[str] = []
    connection = McpConnection(opener(log))  # type: ignore[arg-type]
    with pytest.raises(McpConnectionClosedError):
        await connection.call("crash", {}, 2)
    assert (await connection.call("a", {}, 2))["name"] == "a"
    assert log.count("open") == 2
    await connection.aclose()


async def test_open_failure_is_raised_to_the_caller() -> None:
    @asynccontextmanager
    async def broken() -> AsyncIterator[FakeSession]:
        raise ConnectionRefusedError("nope")
        yield FakeSession([])  # pragma: no cover

    connection = McpConnection(broken)  # type: ignore[arg-type]
    with pytest.raises(ConnectionRefusedError):
        await connection.call("a", {}, 2)


async def test_idle_session_closes_itself() -> None:
    log: list[str] = []
    connection = McpConnection(opener(log), idle_secs=0.1)  # type: ignore[arg-type]
    await connection.call("a", {}, 2)
    await asyncio.sleep(0.3)
    assert not connection.alive
    assert log[-1] == "close"
