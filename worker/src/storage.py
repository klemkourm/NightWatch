"""Audio storage abstraction and Supabase Storage implementation (Phase 2, Step 2.1.2).

Pipeline stages and agents depend strictly on the ``AudioStorage`` protocol so
switching from Supabase Storage (``brief-audio``) to Cloudflare R2 remains a
1-file swap (ADR-003).
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable
from urllib.parse import quote

import httpx


class StorageError(RuntimeError):
    """Raised when an audio storage upload, signing, or deletion call fails."""


def normalize_object_path(object_path: str) -> str:
    """Normalize and validate an audio object key (no empty segments or traversal)."""
    cleaned = object_path.strip().lstrip("/")
    if not cleaned:
        raise ValueError("object_path must not be empty")
    parts = cleaned.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError(f"Invalid object_path {object_path!r}: path traversal or empty segment")
    return "/".join(parts)


@runtime_checkable
class AudioStorage(Protocol):
    """Backend-agnostic storage contract for brief and deep-dive MP3 artifacts."""

    async def upload_mp3(self, object_path: str, audio_bytes: bytes) -> str:
        """Upload MP3 bytes at ``object_path`` and return the stored object path."""
        ...

    async def get_playback_url(self, object_path: str, expires_in_sec: int | None = None) -> str:
        """Return a playable (signed) URL for ``object_path``."""
        ...


class SupabaseAudioStorage:
    """Supabase Storage implementation targeting the private ``brief-audio`` bucket."""

    def __init__(
        self,
        *,
        supabase_url: str,
        service_role_key: str,
        bucket: str = "brief-audio",
        default_signed_url_ttl_sec: int = 3600,
        timeout_sec: float = 60.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url = supabase_url.strip().rstrip("/")
        if not self._base_url.startswith(("http://", "https://")):
            raise ValueError(
                f"supabase_url must start with http:// or https://, got {supabase_url!r}"
            )
        if not service_role_key.strip():
            raise ValueError("service_role_key must not be empty")
        if not bucket.strip():
            raise ValueError("bucket must not be empty")
        if default_signed_url_ttl_sec <= 0:
            raise ValueError("default_signed_url_ttl_sec must be > 0")

        self._service_role_key = service_role_key.strip()
        self._bucket = bucket.strip()
        self._default_ttl_sec = default_signed_url_ttl_sec
        self._timeout_sec = timeout_sec
        self._external_client = client

    def _auth_headers(self) -> dict[str, str]:
        return {
            "apikey": self._service_role_key,
            "Authorization": f"Bearer {self._service_role_key}",
        }

    def _encode_path(self, object_path: str) -> str:
        return quote(object_path, safe="/")

    async def _request(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        content: bytes | None = None,
        json_body: dict[str, object] | None = None,
    ) -> httpx.Response:
        merged_headers = self._auth_headers()
        if headers:
            merged_headers.update(headers)

        if self._external_client is not None:
            return await self._external_client.request(
                method,
                f"{self._base_url}{path}",
                headers=merged_headers,
                content=content,
                json=json_body,
            )

        async with httpx.AsyncClient(timeout=self._timeout_sec) as client:
            return await client.request(
                method,
                f"{self._base_url}{path}",
                headers=merged_headers,
                content=content,
                json=json_body,
            )

    async def upload_mp3(self, object_path: str, audio_bytes: bytes) -> str:
        """Upload MP3 bytes to Supabase Storage with upsert enabled."""
        normalized = normalize_object_path(object_path)
        if not audio_bytes:
            raise ValueError("audio_bytes must not be empty")

        encoded = self._encode_path(normalized)
        resp = await self._request(
            "POST",
            f"/storage/v1/object/{self._bucket}/{encoded}",
            headers={
                "Content-Type": "audio/mpeg",
                "x-upsert": "true",
            },
            content=audio_bytes,
        )
        if resp.status_code not in {200, 201}:
            raise StorageError(
                f"Failed to upload {normalized!r} to bucket {self._bucket!r} "
                f"(HTTP {resp.status_code}): {resp.text}"
            )
        return normalized

    async def get_playback_url(self, object_path: str, expires_in_sec: int | None = None) -> str:
        """Mint a signed playback URL for an object in the private bucket."""
        normalized = normalize_object_path(object_path)
        ttl = self._default_ttl_sec if expires_in_sec is None else expires_in_sec
        if ttl <= 0:
            raise ValueError("expires_in_sec must be > 0")

        encoded = self._encode_path(normalized)
        resp = await self._request(
            "POST",
            f"/storage/v1/object/sign/{self._bucket}/{encoded}",
            headers={"Content-Type": "application/json"},
            json_body={"expiresIn": ttl},
        )
        if resp.status_code != 200:
            raise StorageError(
                f"Failed to sign playback URL for {normalized!r} "
                f"(HTTP {resp.status_code}): {resp.text}"
            )

        payload = resp.json()
        signed_url = payload.get("signedURL") or payload.get("signedUrl")
        if not isinstance(signed_url, str) or not signed_url.strip():
            raise StorageError(f"Unexpected sign response payload: {payload!r}")

        if signed_url.startswith(("http://", "https://")):
            return signed_url
        if signed_url.startswith("/storage/v1/"):
            return f"{self._base_url}{signed_url}"
        if not signed_url.startswith("/"):
            signed_url = f"/{signed_url}"
        return f"{self._base_url}/storage/v1{signed_url}"

    async def delete_object(self, object_path: str) -> None:
        """Delete an object from the bucket (used for cleanup and maintenance)."""
        normalized = normalize_object_path(object_path)
        encoded = self._encode_path(normalized)
        resp = await self._request(
            "DELETE",
            f"/storage/v1/object/{self._bucket}/{encoded}",
        )
        if resp.status_code not in {200, 204}:
            raise StorageError(
                f"Failed to delete {normalized!r} from bucket {self._bucket!r} "
                f"(HTTP {resp.status_code}): {resp.text}"
            )
