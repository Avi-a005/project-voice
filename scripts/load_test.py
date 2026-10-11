"""Load test for a running Project Voice stack.

Each virtual user gets its own workspace, API key and agent (backed by a built-in fake
language model that streams a reply at a fixed speed), then loops: read calls
(account, agents, conversations) and text conversations with streamed replies.
Afterwards it prints latency percentiles per request type and removes what it created.

Run from apps/api (it uses the API's Python environment):

    uv run python ../../scripts/load_test.py --base-url http://127.0.0.1:8000 --users 20
    uv run python ../../scripts/load_test.py --base-url https://localhost/api --insecure \
        --llm-url-for-api http://host.docker.internal:18090/v1 --users 50 --duration 120

The API must allow private network provider URLs for the fake model
(the default in development; PROVIDER_ALLOW_PRIVATE_NETWORKS=true for Docker).
Per-workspace limits (CHAT_MESSAGES_PER_MINUTE, API_RATE_LIMIT_PER_MINUTE) still apply;
each user paces itself below the defaults, and any 429 is reported.
"""

# Random choices only vary the simulated users' timing and questions.
# ruff: noqa: S311

from __future__ import annotations

import argparse
import asyncio
import json
import math
import multiprocessing
import random
import secrets
import sys
import time
from collections import defaultdict
from collections.abc import Awaitable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

QUESTIONS = [
    "What are your opening hours?",
    "Can I book a haircut for Friday afternoon?",
    "How much does a colour treatment cost?",
    "Do you have parking nearby?",
    "I need to move my appointment to next week.",
]


# --------------------------------------------------------------------- fake model
def fake_model(tokens: int, token_delay: float) -> Starlette:
    """OpenAI-compatible chat endpoint that streams `tokens` words, one every `token_delay` s."""

    async def chat(request: Request) -> Any:
        body = await request.json()
        count = 1 if body.get("max_tokens") == 1 else tokens

        async def stream() -> Any:
            for i in range(count):
                await asyncio.sleep(token_delay)
                chunk = {"choices": [{"index": 0, "delta": {"content": f"word{i} "}}]}
                yield f"data: {json.dumps(chunk)}\n\n"
            done = {
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 200, "completion_tokens": count},
            }
            yield f"data: {json.dumps(done)}\n\ndata: [DONE]\n\n"

        return StreamingResponse(stream(), media_type="text/event-stream")

    async def models(_: Request) -> Any:
        return JSONResponse({"object": "list", "data": [{"id": "load-test", "object": "model"}]})

    return Starlette(
        routes=[
            Route("/v1/chat/completions", chat, methods=["POST"]),
            Route("/v1/models", models, methods=["GET"]),
        ]
    )


# --------------------------------------------------------------------- measurements
@dataclass
class Stats:
    latencies: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))
    first_token: list[float] = field(default_factory=list)
    statuses: dict[str, dict[int, int]] = field(
        default_factory=lambda: defaultdict(lambda: defaultdict(int))
    )
    errors: dict[str, int] = field(default_factory=lambda: defaultdict(int))

    def export(self) -> dict[str, Any]:
        return {
            "latencies": dict(self.latencies),
            "first_token": self.first_token,
            "statuses": {k: dict(v) for k, v in self.statuses.items()},
            "errors": dict(self.errors),
        }

    def merge(self, part: dict[str, Any]) -> None:
        for name, values in part["latencies"].items():
            self.latencies[name].extend(values)
        self.first_token.extend(part["first_token"])
        for name, counts in part["statuses"].items():
            for status, count in counts.items():
                self.statuses[name][int(status)] += count
        for name, count in part["errors"].items():
            self.errors[name] += count

    def record(self, name: str, status: int, seconds: float) -> None:
        self.statuses[name][status] += 1
        if status < 400:
            self.latencies[name].append(seconds * 1000)


def pct(values: list[float], p: float) -> float:
    if not values:
        return float("nan")
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(p / 100 * len(ordered)) - 1))
    return ordered[index]


# --------------------------------------------------------------------- setup
@dataclass
class Tenant:
    workspace_id: str
    key: str
    agent_id: str


class Setup:
    def __init__(self, http: httpx.AsyncClient, origin: str) -> None:
        self.http = http
        self.origin = origin
        self.created: list[str] = []  # workspace ids, removed by cleanup()

    def session_headers(self, workspace_id: str | None = None) -> dict[str, str]:
        headers = {"Origin": self.origin}
        if workspace_id:
            headers["X-Workspace-Id"] = workspace_id
        return headers

    async def account(self) -> None:
        email = f"load-{secrets.token_hex(4)}@example.com"
        response = await self.http.post(
            "/v1/auth/register",
            json={
                "email": email,
                "password": "load-test-password-123",
                "display_name": "Load test",
            },
            headers=self.session_headers(),
        )
        if response.status_code != 201:
            sys.exit(
                f"Could not create the load-test account: {response.status_code} {response.text}"
            )
        # Sign-up also creates a personal workspace; remove it with the others.
        workspaces = await self.http.get("/v1/workspaces")
        self.created.extend(w["id"] for w in workspaces.json())

    async def tenant(self, index: int, llm_url: str) -> Tenant:
        ws = await self.http.post(
            "/v1/workspaces", json={"name": f"Load test {index}"}, headers=self.session_headers()
        )
        ws.raise_for_status()
        workspace_id = ws.json()["id"]
        self.created.append(workspace_id)
        key = await self.http.post(
            "/v1/api-keys",
            json={"name": "load test", "role": "admin", "expires_in_days": 1},
            headers=self.session_headers(workspace_id),
        )
        key.raise_for_status()
        auth = {"Authorization": "Bearer " + key.json()["key"]}
        credential = await self.http.post(
            "/v1/credentials",
            json={
                "provider": "openai_compatible",
                "label": "Fake model",
                "values": {"base_url": llm_url},
            },
            headers=auth,
        )
        credential.raise_for_status()
        agent = await self.http.post(
            "/v1/agents", json={"name": "Load agent", "template": "booking"}, headers=auth
        )
        agent.raise_for_status()
        config = agent.json()["config"]
        config["llm"] = {
            "credential_id": credential.json()["id"],
            "model": "load-test",
            "max_tokens": 120,
        }
        patched = await self.http.patch(
            "/v1/agents/" + agent.json()["id"], json={"config": config}, headers=auth
        )
        patched.raise_for_status()
        return Tenant(workspace_id, key.json()["key"], agent.json()["id"])

    async def cleanup(self) -> int:
        removed = 0
        for workspace_id in self.created:
            response = await self.http.delete(
                "/v1/workspace", headers=self.session_headers(workspace_id)
            )
            removed += response.status_code in (200, 204)
        return removed


# --------------------------------------------------------------------- virtual user
async def timed(stats: Stats, name: str, call: Awaitable[httpx.Response]) -> httpx.Response | None:
    start = time.perf_counter()
    try:
        response = await call
    except httpx.HTTPError as exc:
        stats.errors[f"{name}: {type(exc).__name__}"] += 1
        return None
    stats.record(name, response.status_code, time.perf_counter() - start)
    return response


async def chat_turn(
    http: httpx.AsyncClient, stats: Stats, auth: dict[str, str], conversation_id: str
) -> None:
    start = time.perf_counter()
    first: float | None = None
    status = 0
    try:
        async with http.stream(
            "POST",
            f"/v1/conversations/{conversation_id}/messages",
            json={"content": random.choice(QUESTIONS)},
            headers=auth,
        ) as response:
            status = response.status_code
            async for line in response.aiter_lines():
                if first is None and line.startswith("event: delta"):
                    first = time.perf_counter() - start
    except httpx.HTTPError as exc:
        stats.errors[f"chat message: {type(exc).__name__}"] += 1
        return
    stats.record("chat message (full reply)", status, time.perf_counter() - start)
    if first is not None:
        stats.first_token.append(first * 1000)


async def virtual_user(
    http: httpx.AsyncClient, tenant: Tenant, stats: Stats, until: float, think: float
) -> None:
    auth = {"Authorization": "Bearer " + tenant.key}
    conversation_id: str | None = None
    turns = 0
    await asyncio.sleep(random.uniform(0, think))  # spread the start
    while time.time() < until:
        action = random.random()
        if action < 0.5:
            name, path = random.choice(
                [
                    ("GET account", "/v1/auth/me"),
                    ("GET agents", "/v1/agents"),
                    ("GET agent", f"/v1/agents/{tenant.agent_id}"),
                    ("GET conversations", f"/v1/agents/{tenant.agent_id}/conversations"),
                ]
            )
            await timed(stats, name, http.get(path, headers=auth))
        else:
            if conversation_id is None or turns >= 4:
                response = await timed(
                    stats,
                    "start conversation",
                    http.post(f"/v1/agents/{tenant.agent_id}/conversations", json={}, headers=auth),
                )
                if response is None or response.status_code != 201:
                    await asyncio.sleep(think)
                    continue
                conversation_id, turns = response.json()["id"], 0
            await chat_turn(http, stats, auth, conversation_id)
            turns += 1
        await asyncio.sleep(random.uniform(0.5 * think, 1.5 * think))


# --------------------------------------------------------------------- report
def report(stats: Stats, elapsed: float, users: int, token_delay: float) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    total = 0
    failed = 0
    for name in sorted(stats.statuses):
        counts = stats.statuses[name]
        n = sum(counts.values())
        bad = sum(c for s, c in counts.items() if s >= 400)
        total += n
        failed += bad
        lat = stats.latencies[name]
        rows.append(
            {
                "request": name,
                "count": n,
                "errors": {str(s): c for s, c in counts.items() if s >= 400},
                "p50_ms": round(pct(lat, 50), 1),
                "p95_ms": round(pct(lat, 95), 1),
                "p99_ms": round(pct(lat, 99), 1),
                "max_ms": round(max(lat), 1) if lat else None,
            }
        )
    failed += sum(stats.errors.values())
    ft = stats.first_token
    summary = {
        "users": users,
        "seconds": round(elapsed, 1),
        "requests": total,
        "requests_per_second": round(total / elapsed, 1),
        "failed": failed,
        "connection_errors": dict(stats.errors),
        "first_word": {
            "count": len(ft),
            "p50_ms": round(pct(ft, 50), 1),
            "p95_ms": round(pct(ft, 95), 1),
            "p99_ms": round(pct(ft, 99), 1),
            "model_first_word_ms": round(token_delay * 1000, 1),
        },
        "requests_by_type": rows,
    }
    print()
    rate = total / elapsed
    print(f"{users} users for {elapsed:.0f} s: {total} requests ({rate:.1f}/s), {failed} failed")
    print()
    print(
        f"{'request':<28}{'count':>7}{'p50 ms':>9}{'p95 ms':>9}{'p99 ms':>9}{'max ms':>9}  errors"
    )
    for r in rows:
        print(
            f"{r['request']:<28}{r['count']:>7}{r['p50_ms']:>9}{r['p95_ms']:>9}{r['p99_ms']:>9}"
            f"{(r['max_ms'] or 0):>9}  {r['errors'] or ''}"
        )
    if ft:
        print(
            f"\nFirst word of a reply: p50 {pct(ft, 50):.0f} ms, p95 {pct(ft, 95):.0f} ms, "
            f"p99 {pct(ft, 99):.0f} ms (the fake model itself takes {token_delay * 1000:.0f} ms)"
        )
    if stats.errors:
        print("Connection errors:", dict(stats.errors))
    return summary


# --------------------------------------------------------------------- processes
def serve_model(tokens: int, token_delay: float, port: int) -> None:
    """Runs the fake model in its own process, so it never competes with the users."""
    uvicorn.run(fake_model(tokens, token_delay), host="127.0.0.1", port=port, log_level="warning")


async def _run_users(
    base: str, insecure: bool, tenants: list[Tenant], until: float, think: float
) -> dict[str, Any]:
    stats = Stats()
    limits = httpx.Limits(max_connections=len(tenants) * 2 + 10)
    async with httpx.AsyncClient(
        base_url=base, verify=not insecure, timeout=60, limits=limits
    ) as http:
        await asyncio.gather(*(virtual_user(http, t, stats, until, think) for t in tenants))
    return stats.export()


def run_users(
    base: str, insecure: bool, tenants: list[Tenant], until: float, think: float
) -> dict[str, Any]:
    """One worker process: a share of the virtual users."""
    return asyncio.run(_run_users(base, insecure, tenants, until, think))


async def wait_for_model(port: int) -> None:
    async with httpx.AsyncClient() as http:
        for _ in range(100):
            try:
                await http.get(f"http://127.0.0.1:{port}/v1/models", timeout=1)
            except httpx.HTTPError:
                await asyncio.sleep(0.1)
            else:
                return
    sys.exit("The fake model did not start")


# --------------------------------------------------------------------- main
async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--base-url",
        default="http://127.0.0.1:8000",
        help="API root (Docker: https://localhost/api)",
    )
    parser.add_argument("--origin", help="dashboard origin for cookie requests (default: derived)")
    parser.add_argument("--users", type=int, default=20)
    parser.add_argument("--duration", type=float, default=60, help="seconds of load")
    parser.add_argument(
        "--think", type=float, default=2.0, help="average pause between a user's actions (s)"
    )
    parser.add_argument(
        "--processes",
        type=int,
        help="processes simulating users (default: one per 25 users), so the test tool "
        "itself never becomes the bottleneck",
    )
    parser.add_argument("--tokens", type=int, default=30, help="words per fake reply")
    parser.add_argument(
        "--token-delay", type=float, default=0.02, help="seconds between fake words"
    )
    parser.add_argument("--mock-port", type=int, default=18090)
    parser.add_argument("--llm-url-for-api", help="fake model URL as the API sees it")
    parser.add_argument("--insecure", action="store_true", help="accept a self-signed certificate")
    parser.add_argument(
        "--keep", action="store_true", help="do not delete the load-test workspaces"
    )
    parser.add_argument("--json", help="also write the results to this file")
    args = parser.parse_args()

    base = args.base_url.rstrip("/")
    if args.origin:
        origin = args.origin
    elif base.endswith("/api"):
        origin = base[: -len("/api")]
    else:
        origin = "http://localhost:3000"
    llm_url = args.llm_url_for_api or f"http://127.0.0.1:{args.mock_port}/v1"
    processes = args.processes or max(1, math.ceil(args.users / 25))

    model = multiprocessing.Process(
        target=serve_model, args=(args.tokens, args.token_delay, args.mock_port), daemon=True
    )
    model.start()
    try:
        await wait_for_model(args.mock_port)
        async with httpx.AsyncClient(base_url=base, verify=not args.insecure, timeout=60) as http:
            setup = Setup(http, origin)
            print(f"Setting up {args.users} workspaces on {base} ...")
            await setup.account()
            tenants: list[Tenant] = []
            try:
                for i in range(args.users):
                    tenants.append(await setup.tenant(i, llm_url))
                print(
                    f"Running {args.users} users for {args.duration:.0f} s "
                    f"in {processes} process(es) ..."
                )
                stats = Stats()
                started = time.time()
                until = started + args.duration
                shares = [tenants[i::processes] for i in range(processes)]
                loop = asyncio.get_running_loop()
                with ProcessPoolExecutor(processes) as pool:
                    parts = await asyncio.gather(
                        *(
                            loop.run_in_executor(
                                pool, run_users, base, args.insecure, share, until, args.think
                            )
                            for share in shares
                            if share
                        )
                    )
                for part in parts:
                    stats.merge(part)
                summary = report(stats, time.time() - started, args.users, args.token_delay)
                if args.json:
                    await asyncio.to_thread(
                        Path(args.json).write_text, json.dumps(summary, indent=2), "utf-8"
                    )
            finally:
                if not args.keep and setup.created:
                    removed = await setup.cleanup()
                    print(f"\nRemoved {removed} of {len(setup.created)} load-test workspaces.")
    finally:
        model.terminate()


if __name__ == "__main__":
    asyncio.run(main())
