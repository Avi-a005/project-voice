from app.core.logging import REDACTED, redact_secrets


def test_redacts_sensitive_keys() -> None:
    event = redact_secrets(
        None, "info", {"event": "x", "password": "hunter2", "Authorization": "Bearer abc", "ok": 1}
    )
    assert event["password"] == REDACTED
    assert event["Authorization"] == REDACTED
    assert event["ok"] == 1


def test_redacts_nested_and_inline_secrets() -> None:
    key = "pv_live_abcd1234_" + "A" * 40
    event = redact_secrets(
        None,
        "info",
        {
            "event": f"calling with {key}",
            "headers": {"x-api-key": "secret", "accept": "json"},
            "args": ["Bearer tok123", "plain"],
        },
    )
    assert key not in event["event"]
    assert event["headers"] == {"x-api-key": REDACTED, "accept": "json"}
    assert event["args"] == [REDACTED, "plain"]


def test_redacts_tokens_in_urls() -> None:
    message = '127.0.0.1 - "WebSocket /v1/voice/ws?token=SOY2InnnFg8X&x=1" 403'
    event = redact_secrets(None, "info", {"event": message})
    assert "SOY2InnnFg8X" not in event["event"]
    assert "?token=" + REDACTED + "&x=1" in event["event"]
