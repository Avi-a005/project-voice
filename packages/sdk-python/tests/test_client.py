from __future__ import annotations

import json
import time

import httpx
import pytest

from projectvoice import (
    APIConnectionError,
    AsyncProjectVoice,
    AuthenticationError,
    NotFoundError,
    ProjectVoice,
    RateLimitError,
    ServerError,
    ValidationError,
    WebhookVerificationError,
    construct_event,
)
from projectvoice._core import _delay
from projectvoice.webhooks import signature

BASE = "https://voice.example.com/api"


def problem(status: int, code: str, detail: str = "nope") -> httpx.Response:
    return httpx.Response(
        status,
        json={"status": status, "code": code, "detail": detail, "request_id": "req_1"},
        headers={"content-type": "application/problem+json"},
    )


def client(handler: httpx.MockTransport, **kw: object) -> ProjectVoice:
    return ProjectVoice(
        api_key="pv_test_key",
        base_url=BASE,
        http_client=httpx.Client(transport=handler),
        **kw,  # type: ignore[arg-type]
    )


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(time, "sleep", lambda _s: None)


def test_requests_carry_auth_and_build_urls() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[{"id": "c1"}])

    pv = client(httpx.MockTransport(handler))
    assert pv.list_calls(limit=5, agent_id=None) == [{"id": "c1"}]
    assert pv.get_call("a/b") == [{"id": "c1"}]
    first, second = seen
    assert first.headers["authorization"] == "Bearer pv_test_key"
    assert first.headers["user-agent"].startswith("project-voice-python/")
    assert str(first.url) == BASE + "/v1/calls?limit=5"
    assert second.url.raw_path == b"/api/v1/calls/a%2Fb"  # path segments are escaped


def test_errors_map_to_exceptions() -> None:
    responses = {
        "/api/v1/agents": problem(401, "invalid_api_key"),
        "/api/v1/calls/x": problem(404, "not_found", "Call not found"),
        "/api/v1/campaigns": problem(422, "validation_error"),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return responses[request.url.path]

    pv = client(httpx.MockTransport(handler))
    with pytest.raises(AuthenticationError):
        pv.list_agents()
    with pytest.raises(NotFoundError) as missing:
        pv.get_call("x")
    assert missing.value.status == 404
    assert missing.value.code == "not_found"
    assert missing.value.detail == "Call not found"
    assert missing.value.request_id == "req_1"
    with pytest.raises(ValidationError):
        pv.list_campaigns()


def test_safe_requests_are_retried() -> None:
    attempts = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] < 3:
            return problem(503, "service_unavailable")
        return httpx.Response(200, json=[])

    pv = client(httpx.MockTransport(handler))
    assert pv.list_agents() == []
    assert attempts["n"] == 3


def test_retries_stop_and_raise() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"code": "rate_limited"}, headers={"retry-after": "7"})

    pv = client(httpx.MockTransport(handler), max_retries=1)
    with pytest.raises(RateLimitError) as limited:
        pv.list_agents()
    assert limited.value.retry_after == 7


def test_unsafe_posts_are_not_retried() -> None:
    attempts = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        return problem(503, "service_unavailable")

    pv = client(httpx.MockTransport(handler))
    with pytest.raises(ServerError):
        pv.create_campaign({"name": "x"})  # type: ignore[typeddict-item]
    assert attempts["n"] == 1


def test_idempotent_posts_are_retried_with_one_key() -> None:
    keys: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        keys.append(request.headers["idempotency-key"])
        if len(keys) == 1:
            raise httpx.ConnectError("reset", request=request)
        return httpx.Response(201, json={"id": "call_1"})

    pv = client(httpx.MockTransport(handler))
    call = pv.place_call({"agent_id": "a", "phone_number_id": "n", "to": "+14155550100"})  # type: ignore[typeddict-item]
    assert call == {"id": "call_1"}
    assert len(keys) == 2
    assert keys[0] == keys[1]  # the same key on the retry, so the server dials once
    pv.place_call({"to": "+1"}, idempotency_key="mine")  # type: ignore[typeddict-item]
    assert keys[-1] == "mine"


def test_connection_errors() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    with pytest.raises(APIConnectionError):
        client(httpx.MockTransport(handler), max_retries=0).list_agents()


def test_streamed_replies() -> None:
    body = (
        'event: user\ndata: {"id": "m1"}\n\n'
        'event: delta\ndata: {"text": "Hel"}\n\n'
        'event: delta\ndata: {"text": "lo"}\n\n'
        'event: done\ndata: {"message": {"content": "Hello"}}\n\n'
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content) == {"content": "hi"}
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    events = list(client(httpx.MockTransport(handler)).send_message("c1", {"content": "hi"}))
    assert [e.event for e in events] == ["user", "delta", "delta", "done"]
    assert "".join(e.data["text"] for e in events if e.event == "delta") == "Hello"


async def test_async_client() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/messages"):
            return httpx.Response(200, text='event: delta\ndata: {"text": "ok"}\n\n')
        return httpx.Response(200, json={"id": "agent_1"})

    async with AsyncProjectVoice(
        api_key="k",
        base_url=BASE,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    ) as pv:
        assert await pv.get_agent("agent_1") == {"id": "agent_1"}
        events = [e async for e in pv.send_message("c1", {"content": "hi"})]
        assert events[0].data == {"text": "ok"}


def test_api_key_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PROJECT_VOICE_API_KEY", raising=False)
    with pytest.raises(ValueError):
        ProjectVoice(base_url=BASE)
    monkeypatch.setenv("PROJECT_VOICE_API_KEY", "pv_env")
    assert ProjectVoice(base_url=BASE)._headers["authorization"] == "Bearer pv_env"


def test_backoff_honours_retry_after() -> None:
    assert _delay(0, httpx.Response(429, headers={"retry-after": "3"})) == 3
    assert _delay(0, httpx.Response(429, headers={"retry-after": "999"})) == 8
    assert 0.3 <= _delay(0, None) <= 0.7


def test_webhook_verification() -> None:
    secret = "whsec_test"
    body = json.dumps({"id": "evt_1", "type": "call.ended", "data": {}}).encode()
    now = int(time.time())
    headers = {
        "PV-Webhook-Id": "evt_1",
        "PV-Webhook-Timestamp": str(now),
        "PV-Webhook-Signature": signature(secret, "evt_1", now, body),
    }
    assert construct_event(body, headers, secret)["type"] == "call.ended"
    with pytest.raises(WebhookVerificationError):
        construct_event(body + b" ", headers, secret)
    with pytest.raises(WebhookVerificationError):
        construct_event(body, headers, "whsec_other")
    old = {**headers, "PV-Webhook-Timestamp": str(now - 3600)}
    old["PV-Webhook-Signature"] = signature(secret, "evt_1", now - 3600, body)
    with pytest.raises(WebhookVerificationError):
        construct_event(body, old, secret)
    with pytest.raises(WebhookVerificationError):
        construct_event(body, {"PV-Webhook-Id": "evt_1"}, secret)


def test_signature_matches_the_platform() -> None:
    # Computed by the API (app.webhooks.signing.signature) for the same inputs.
    assert signature("whsec_x", "e", 1000, b'{"a":1}') == (
        "v1=2a4e9255281885eafb0b12d8f3d1501a0309c5d8803e349e985fc376cf04b6c6"
    )
