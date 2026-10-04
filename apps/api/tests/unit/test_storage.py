"""Recording storage: AWS Signature V4, the S3 client and the local folder."""

import asyncio
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from app.storage import RecordingNotFoundError, RecordingStore
from app.storage.s3 import EMPTY_SHA256, S3Client, S3Error, sign_v4
from tests.integration.conftest import make_settings


def test_aws_documented_get_object_signature() -> None:
    # "Example: GET Object" from the AWS Signature Version 4 documentation.
    headers = sign_v4(
        method="GET",
        url="https://examplebucket.s3.amazonaws.com/test.txt",
        headers={"Range": "bytes=0-9"},
        payload_sha256=EMPTY_SHA256,
        access_key="AKIAIOSFODNN7EXAMPLE",
        secret_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
        region="us-east-1",
        now=datetime(2013, 5, 24, tzinfo=UTC),
    )
    auth = headers["authorization"]
    assert "Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request" in auth
    assert "SignedHeaders=host;range;x-amz-content-sha256;x-amz-date" in auth
    assert auth.endswith(
        "Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"
    )


class FakeS3:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if not request.headers.get("authorization", "").startswith("AWS4-HMAC-SHA256"):
            return httpx.Response(403)
        path = request.url.path
        if request.method == "PUT":
            self.objects[path] = request.read()
            return httpx.Response(200)
        if path not in self.objects:
            return httpx.Response(404)
        if request.method == "DELETE":
            del self.objects[path]
            return httpx.Response(204)
        return httpx.Response(200, content=self.objects[path])


def _s3_settings() -> dict[str, object]:
    return {
        "recordings_storage": "s3",
        "s3_endpoint": "http://minio:9000",
        "s3_bucket": "voice",
        "s3_access_key_id": "minio",
        "s3_secret_access_key": "minio-secret",
    }


async def test_s3_recordings_round_trip() -> None:
    fake = FakeS3()
    store = RecordingStore(
        make_settings(**_s3_settings()), httpx.AsyncClient(transport=httpx.MockTransport(fake))
    )
    workspace, conversation = uuid.uuid4(), uuid.uuid4()
    ref = await store.save(workspace, conversation, b"RIFF....WAVE")
    assert ref == f"s3://voice/recordings/{workspace}/{conversation}.wav"
    assert f"/voice/recordings/{workspace}/{conversation}.wav" in fake.objects
    chunks = await store.open(ref)
    assert b"".join([c async for c in chunks]) == b"RIFF....WAVE"
    await store.delete(ref)
    assert fake.objects == {}
    with pytest.raises(RecordingNotFoundError):
        await store.open(ref)
    with pytest.raises(RecordingNotFoundError):
        await store.open("s3://another-bucket/x.wav")
    await store.aclose()


async def test_s3_errors_are_reported() -> None:
    client = S3Client(
        "http://minio:9000",
        "voice",
        "us-east-1",
        "k",
        "s",
        httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(403))),
    )
    with pytest.raises(S3Error, match="HTTP 403"):
        await client.put("a.wav", b"x", "audio/wav")
    virtual = S3Client("https://s3.amazonaws.com", "voice", "us-east-1", "k", "s", client.http)
    virtual.path_style = False
    assert virtual.url("a b.wav") == "https://voice.s3.amazonaws.com/a%20b.wav"


async def test_local_recordings_stay_inside_the_folder(tmp_path: Path) -> None:
    store = RecordingStore(make_settings(recordings_dir=str(tmp_path)))
    ref = await store.save(uuid.uuid4(), uuid.uuid4(), b"wav")
    assert b"".join([c async for c in await store.open(ref)]) == b"wav"
    outside = tmp_path.parent / "secret.txt"
    outside.write_text("no")
    with pytest.raises(RecordingNotFoundError):
        await store.open(str(outside))
    await store.delete(ref)
    assert not await asyncio.to_thread(Path(ref).exists)


def test_s3_settings_are_required() -> None:
    with pytest.raises(ValueError, match="S3_ENDPOINT"):
        make_settings(recordings_storage="s3")
