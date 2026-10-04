"""A small S3 client (AWS Signature Version 4) for recordings.

Works with AWS S3 and S3-compatible stores (MinIO, Cloudflare R2, Backblaze B2,
Wasabi, Ceph). Only what recordings need: put, get (streamed) and delete.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import quote, urlsplit

import httpx

EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()


class S3Error(Exception):
    """The store refused a request (bad credentials, missing bucket, network)."""


def _hmac(key: bytes, message: str) -> bytes:
    return hmac.new(key, message.encode(), hashlib.sha256).digest()


def sign_v4(
    *,
    method: str,
    url: str,
    headers: Mapping[str, str],
    payload_sha256: str,
    access_key: str,
    secret_key: str,
    region: str,
    now: datetime,
    service: str = "s3",
) -> dict[str, str]:
    """Returns `headers` plus x-amz-date, x-amz-content-sha256 and Authorization."""
    parts = urlsplit(url)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    day = amz_date[:8]
    signed = {k.lower(): v.strip() for k, v in headers.items()}
    signed["host"] = parts.netloc
    signed["x-amz-date"] = amz_date
    signed["x-amz-content-sha256"] = payload_sha256
    query = "&".join(
        sorted(
            quote(k, safe="-_.~") + "=" + quote(v, safe="-_.~")
            for k, _, v in (p.partition("=") for p in parts.query.split("&") if p)
        )
    )
    names = sorted(signed)
    canonical = "\n".join(
        [
            method,
            quote(parts.path or "/", safe="/-_.~"),
            query,
            "".join(name + ":" + signed[name] + "\n" for name in names),
            ";".join(names),
            payload_sha256,
        ]
    )
    scope = f"{day}/{region}/{service}/aws4_request"
    to_sign = "\n".join(
        ["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()]
    )
    key = _hmac(("AWS4" + secret_key).encode(), day)
    for part in (region, service, "aws4_request"):
        key = _hmac(key, part)
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    signed["authorization"] = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, "
        f"SignedHeaders={';'.join(names)}, Signature={signature}"
    )
    signed.pop("host")  # httpx sets it from the URL
    return signed


@dataclass
class S3Client:
    endpoint: str  # https://s3.eu-west-1.amazonaws.com or http://minio:9000
    bucket: str
    region: str
    access_key: str
    secret_key: str
    http: httpx.AsyncClient
    path_style: bool = True  # bucket in the path (MinIO); false: bucket.host

    def url(self, key: str) -> str:
        base = self.endpoint.rstrip("/")
        if self.path_style:
            return f"{base}/{self.bucket}/{quote(key, safe='/-_.~')}"
        scheme, _, host = base.partition("://")
        return f"{scheme}://{self.bucket}.{host}/{quote(key, safe='/-_.~')}"

    def _headers(
        self, method: str, url: str, payload_sha256: str, extra: Mapping[str, str] | None = None
    ) -> dict[str, str]:
        return sign_v4(
            method=method,
            url=url,
            headers=extra or {},
            payload_sha256=payload_sha256,
            access_key=self.access_key,
            secret_key=self.secret_key,
            region=self.region,
            now=datetime.now(UTC),
        )

    async def ensure_bucket(self) -> bool:
        """Creates the bucket if it does not exist. Returns True when it was created."""
        base = self.url("").rstrip("/")
        headers = self._headers("HEAD", base, EMPTY_SHA256)
        try:
            head = await self.http.head(base, headers=headers, timeout=15)
            if head.status_code == 200:
                return False
            headers = self._headers("PUT", base, EMPTY_SHA256)
            created = await self.http.put(base, headers=headers, timeout=15)
        except httpx.HTTPError as exc:
            raise S3Error(f"Object storage unreachable ({type(exc).__name__})") from exc
        if created.status_code not in (200, 201):
            raise S3Error(f"Could not create the bucket (HTTP {created.status_code})")
        return True

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        url = self.url(key)
        headers = self._headers(
            "PUT", url, hashlib.sha256(data).hexdigest(), {"content-type": content_type}
        )
        try:
            response = await self.http.put(url, content=data, headers=headers, timeout=60)
        except httpx.HTTPError as exc:
            raise S3Error(f"Object storage unreachable ({type(exc).__name__})") from exc
        if response.status_code not in (200, 201):
            raise S3Error(f"Object storage refused the upload (HTTP {response.status_code})")

    async def stream(self, key: str) -> AsyncIterator[bytes]:
        url = self.url(key)
        headers = self._headers("GET", url, EMPTY_SHA256)
        try:
            async with self.http.stream("GET", url, headers=headers, timeout=60) as response:
                if response.status_code == 404:
                    raise S3Error("Object not found")
                if response.status_code != 200:
                    raise S3Error(f"Object storage error (HTTP {response.status_code})")
                async for chunk in response.aiter_bytes():
                    yield chunk
        except httpx.HTTPError as exc:
            raise S3Error(f"Object storage unreachable ({type(exc).__name__})") from exc

    async def exists(self, key: str) -> bool:
        url = self.url(key)
        headers = self._headers("HEAD", url, EMPTY_SHA256)
        try:
            response = await self.http.head(url, headers=headers, timeout=15)
        except httpx.HTTPError as exc:
            raise S3Error(f"Object storage unreachable ({type(exc).__name__})") from exc
        return response.status_code == 200

    async def delete(self, key: str) -> None:
        url = self.url(key)
        headers = self._headers("DELETE", url, EMPTY_SHA256)
        try:
            response = await self.http.delete(url, headers=headers, timeout=30)
        except httpx.HTTPError as exc:
            raise S3Error(f"Object storage unreachable ({type(exc).__name__})") from exc
        if response.status_code not in (200, 204, 404):
            raise S3Error(f"Object storage refused the delete (HTTP {response.status_code})")
