"""Long-lived MCP sessions.

The MCP SDK opens sessions inside anyio task groups, which must be entered and
exited by the same task. Tool calls arrive from different tasks (each chat
reply, each pipecat function call), so every session is owned by one background
task and calls are handed to it through a queue. A session stays open for the
lifetime of a tool runtime (one chat reply, one voice call) and closes after
`idle_secs` without calls.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Any

from mcp import ClientSession
from mcp.shared.exceptions import McpError

from app.core.logging import get_logger

log = get_logger(__name__)

SessionOpener = Callable[[], AbstractAsyncContextManager[ClientSession]]
_Request = tuple[str, dict[str, Any], "asyncio.Future[Any]"]


class McpConnectionClosedError(ConnectionError):
    """The session ended before the call could be answered."""


class McpConnection:
    def __init__(self, opener: SessionOpener, *, idle_secs: float = 120) -> None:
        self._opener = opener
        self._idle_secs = idle_secs
        self._queue: asyncio.Queue[_Request | None] = asyncio.Queue()
        self._ready: asyncio.Future[None] | None = None
        self._task: asyncio.Task[None] | None = None
        self.calls = 0

    @property
    def alive(self) -> bool:
        return self._task is not None and not self._task.done()

    async def _start(self) -> None:
        loop = asyncio.get_running_loop()
        self._ready = loop.create_future()
        self._task = asyncio.create_task(self._run(self._ready))
        await asyncio.shield(self._ready)

    async def _run(self, ready: asyncio.Future[None]) -> None:
        pending: _Request | None = None
        try:
            async with self._opener() as session:
                ready.set_result(None)
                while True:
                    try:
                        pending = await asyncio.wait_for(self._queue.get(), self._idle_secs)
                    except TimeoutError:
                        return
                    if pending is None:
                        return
                    name, arguments, future = pending
                    if future.done():
                        pending = None
                        continue
                    try:
                        result = await session.call_tool(name, arguments)
                    except McpError as exc:  # the server answered with an error
                        if not future.done():
                            future.set_exception(exc)
                        pending = None
                        continue
                    if not future.done():
                        future.set_result(result)
                    pending = None
        except BaseException as exc:
            if not ready.done():
                ready.set_exception(exc)
            if pending is not None and not pending[2].done():
                pending[2].set_exception(McpConnectionClosedError(str(exc) or type(exc).__name__))
            if not isinstance(exc, (Exception, asyncio.CancelledError)):
                raise
        finally:
            self._fail_queued()

    def _fail_queued(self) -> None:
        while not self._queue.empty():
            item = self._queue.get_nowait()
            if item is not None and not item[2].done():
                item[2].set_exception(McpConnectionClosedError("session closed"))

    async def call(self, name: str, arguments: dict[str, Any], timeout_secs: float) -> Any:
        """Calls a tool, opening the session first if needed. A call that times out
        closes the session (the server may be stuck); the next call reconnects."""
        try:
            async with asyncio.timeout(timeout_secs):
                if not self.alive:
                    await self._start()
                future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
                await self._queue.put((name, arguments, future))
                result = await future
        except TimeoutError:
            await self._abort()
            raise
        self.calls += 1
        return result

    async def _abort(self) -> None:
        task = self._task
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(BaseException):
                await task

    async def aclose(self) -> None:
        task = self._task
        if task is None or task.done():
            return
        await self._queue.put(None)
        try:
            await asyncio.wait_for(asyncio.shield(task), 5)
        except Exception:
            await self._abort()
