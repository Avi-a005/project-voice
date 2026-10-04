"""Voice session admission and WebSocket security against the real app."""

import uuid
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.main import create_app
from app.services.voice_sessions import VoiceSessionStore, VoiceTicket
from tests.integration.conftest import ORIGIN, make_settings

UNUSED = "http://127.0.0.1:9/v1"


def _close_code(client: TestClient, url: str, origin: str = ORIGIN) -> int:
    """Close code of a WebSocket the server rejects during the handshake."""
    with (
        pytest.raises(WebSocketDisconnect) as info,
        client.websocket_connect(url, headers={"origin": origin}),
    ):
        pass
    return info.value.code  # never contacted: tests stop before audio flows


@pytest.fixture
def client(migrated_db: None) -> Any:
    app = create_app(
        make_settings(trusted_hosts=["testserver"], provider_allow_private_networks=True)
    )
    with TestClient(app, headers={"origin": ORIGIN}) as test_client:
        yield test_client


def _ready_agent(c: TestClient, *, with_stt: bool = True) -> str:
    me = c.post(
        "/v1/auth/register",
        json={
            "email": "voice-" + uuid.uuid4().hex[:8] + "@example.com",
            "password": "a-very-long-password",
            "display_name": "Voice",
        },
    ).json()
    c.headers["x-workspace-id"] = me["workspaces"][0]["id"]

    def cred(provider: str, values: dict[str, str]) -> str:
        body = {"provider": provider, "label": provider, "values": values}
        r = c.post("/v1/credentials", json=body)
        assert r.status_code == 201, r.text
        return str(r.json()["id"])

    llm = cred("openai_compatible", {"base_url": UNUSED})
    tts = cred("openai_compatible_tts", {"base_url": UNUSED, "model": "kokoro"})
    agent = c.post("/v1/agents", json={"name": "Ava", "template": "receptionist"}).json()
    config = agent["config"]
    config["llm"] = {"credential_id": llm, "model": "m"}
    config["voice"] = {"credential_id": tts, "voice_id": "af_heart"}
    if with_stt:
        stt = cred("whisper_compatible", {"base_url": UNUSED, "model": "whisper"})
        config["stt"] = {"credential_id": stt}
    assert c.patch("/v1/agents/" + agent["id"], json={"config": config}).status_code == 200
    return str(agent["id"])


def test_incomplete_voice_setup_is_rejected_up_front(client: TestClient) -> None:
    agent_id = _ready_agent(client, with_stt=False)
    r = client.post("/v1/agents/" + agent_id + "/voice-sessions", json={})
    assert r.status_code == 422
    assert r.json()["code"] == "voice_not_configured"
    assert "speech-to-text" in r.json()["detail"]


def test_session_token_origin_and_single_use(client: TestClient) -> None:
    agent_id = _ready_agent(client)
    r = client.post("/v1/agents/" + agent_id + "/voice-sessions", json={})
    assert r.status_code == 201, r.text
    session = r.json()
    assert session["ws_path"] == "/v1/voice/ws"
    assert session["conversation"]["channel"] == "voice"
    url = session["ws_path"] + "?token=" + session["token"]

    assert _close_code(client, url, origin="https://evil.example") == 4403

    with client.websocket_connect(url, headers={"origin": ORIGIN}) as ws:
        ready = ws.receive_json()
        assert ready["type"] == "ready"
        assert ready["input_sample_rate"] == 16000
        assert ready["services"]["stt"].startswith("whisper_compatible")

    assert _close_code(client, url) == 4401  # token already used


def test_invalid_token(client: TestClient) -> None:
    assert _close_code(client, "/v1/voice/ws?token=nope") == 4401


def test_recording_requires_a_file_inside_the_recordings_dir(client: TestClient) -> None:
    agent_id = _ready_agent(client)
    conversation = client.post("/v1/agents/" + agent_id + "/conversations", json={}).json()
    r = client.get("/v1/conversations/" + conversation["id"] + "/recording")
    assert r.status_code == 404


async def test_concurrency_slots(app: FastAPI) -> None:
    store = VoiceSessionStore(app.state.redis, "s" * 40)
    workspace = uuid.uuid4()
    assert await store.acquire_slot(workspace, limit=1) is True
    assert await store.acquire_slot(workspace, limit=1) is False
    await store.release_slot(workspace)
    assert await store.acquire_slot(workspace, limit=1) is True


async def test_tokens_are_single_use_and_bound(app: FastAPI) -> None:
    store = VoiceSessionStore(app.state.redis, "s" * 40)
    ticket = VoiceTicket(uuid.uuid4(), uuid.uuid4())
    token = await store.issue(ticket)
    assert await store.redeem(token) == ticket
    assert await store.redeem(token) is None
    stored = [k async for k in app.state.redis.scan_iter("voice:token:*")]
    assert all(token not in k for k in stored)  # only a digest is stored
