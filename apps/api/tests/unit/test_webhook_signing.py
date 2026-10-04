from app.webhooks.events import EVENT_TYPES, envelope
from app.webhooks.signing import new_secret, signature, verify


def test_signature_round_trip_and_tampering() -> None:
    secret = new_secret()
    assert secret.startswith("whsec_")
    body = b'{"type":"call.ended"}'
    header = signature(secret, "evt_1", 1_700_000_000, body)
    assert header.startswith("v1=")
    ok = verify(secret, "evt_1", "1700000000", body, header, now=1_700_000_100)
    assert ok
    assert not verify(secret, "evt_1", "1700000000", body + b" ", header, now=1_700_000_100)
    assert not verify(secret, "evt_2", "1700000000", body, header, now=1_700_000_100)
    assert not verify(new_secret(), "evt_1", "1700000000", body, header, now=1_700_000_100)


def test_replay_window_and_rotation() -> None:
    secret, old = new_secret(), new_secret()
    body = b"{}"
    header = signature(secret, "e", 1000, body)
    assert not verify(secret, "e", "1000", body, header, now=1000 + 301)
    assert not verify(secret, "e", "not-a-number", body, header, now=1000)
    both = signature(old, "e", 1000, body) + " " + header  # sent during a rotation
    assert verify(secret, "e", "1000", body, both, now=1000)


def test_envelope_and_catalog() -> None:
    import uuid

    event_id, workspace = uuid.uuid4(), uuid.uuid4()
    event = envelope(event_id, "webhook.test", workspace, {"a": 1})
    assert event["id"] == str(event_id)
    assert event["workspace_id"] == str(workspace)
    assert event["data"] == {"a": 1}
    assert all(t.count(".") >= 1 for t in EVENT_TYPES)
