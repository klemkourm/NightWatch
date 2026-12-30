"""Contract & live integration tests for worker/src/storage.py (Phase 2, Step 2.1.2)."""

from __future__ import annotations

import os
from uuid import uuid4

import httpx
import pytest
import respx
from src.storage import (
    AudioStorage,
    StorageError,
    SupabaseAudioStorage,
    normalize_object_path,
)

BASE_URL = "https://example.supabase.co"
FAKE_MP3 = b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" * 16


def test_normalize_object_path_validation() -> None:
    assert normalize_object_path("/2026-12-26/topic-1/en.mp3") == "2026-12-26/topic-1/en.mp3"
    assert normalize_object_path("  briefs/a.mp3 ") == "briefs/a.mp3"

    for bad in ("", "   ", "/", "../secret.mp3", "2026//topic.mp3", "a/./b.mp3"):
        with pytest.raises(ValueError):
            normalize_object_path(bad)


def test_supabase_audio_storage_init_validation_and_protocol() -> None:
    storage = SupabaseAudioStorage(
        supabase_url=f"{BASE_URL}/",
        service_role_key="service-key",
    )
    assert isinstance(storage, AudioStorage)

    with pytest.raises(ValueError, match="http:// or https://"):
        SupabaseAudioStorage(supabase_url="ftp://bad", service_role_key="k")
    with pytest.raises(ValueError, match="service_role_key"):
        SupabaseAudioStorage(supabase_url=BASE_URL, service_role_key="  ")
    with pytest.raises(ValueError, match="bucket"):
        SupabaseAudioStorage(supabase_url=BASE_URL, service_role_key="k", bucket="")
    with pytest.raises(ValueError, match="default_signed_url_ttl_sec"):
        SupabaseAudioStorage(
            supabase_url=BASE_URL,
            service_role_key="k",
            default_signed_url_ttl_sec=0,
        )


@pytest.mark.asyncio
async def test_upload_sign_and_delete_mp3_contract() -> None:
    storage = SupabaseAudioStorage(
        supabase_url=BASE_URL,
        service_role_key="service-key",
        bucket="brief-audio",
        default_signed_url_ttl_sec=1800,
    )

    with respx.mock(assert_all_called=True) as mock_router:
        upload_route = mock_router.post(
            f"{BASE_URL}/storage/v1/object/brief-audio/2026-12-26/t1/en.mp3"
        ).mock(return_value=httpx.Response(200, json={"Key": "brief-audio/2026-12-26/t1/en.mp3"}))
        sign_route = mock_router.post(
            f"{BASE_URL}/storage/v1/object/sign/brief-audio/2026-12-26/t1/en.mp3"
        ).mock(
            return_value=httpx.Response(
                200,
                json={"signedURL": "/object/sign/brief-audio/2026-12-26/t1/en.mp3?token=abc"},
            )
        )
        delete_route = mock_router.delete(
            f"{BASE_URL}/storage/v1/object/brief-audio/2026-12-26/t1/en.mp3"
        ).mock(return_value=httpx.Response(200, json={"message": "Successfully deleted"}))

        stored_path = await storage.upload_mp3("/2026-12-26/t1/en.mp3", FAKE_MP3)
        assert stored_path == "2026-12-26/t1/en.mp3"
        assert upload_route.calls[0].request.headers["Content-Type"] == "audio/mpeg"
        assert upload_route.calls[0].request.headers["x-upsert"] == "true"
        assert upload_route.calls[0].request.headers["Authorization"] == "Bearer service-key"

        signed_url = await storage.get_playback_url(stored_path)
        assert (
            signed_url
            == f"{BASE_URL}/storage/v1/object/sign/brief-audio/2026-12-26/t1/en.mp3?token=abc"
        )
        assert sign_route.calls[0].request.read() == b'{"expiresIn":1800}'

        await storage.delete_object(stored_path)
        assert delete_route.called


@pytest.mark.asyncio
async def test_get_playback_url_variants_and_errors() -> None:
    async with httpx.AsyncClient() as external_client:
        storage = SupabaseAudioStorage(
            supabase_url=BASE_URL,
            service_role_key="service-key",
            client=external_client,
        )

        with pytest.raises(ValueError, match="audio_bytes"):
            await storage.upload_mp3("a/b.mp3", b"")
        with pytest.raises(ValueError, match="expires_in_sec"):
            await storage.get_playback_url("a/b.mp3", expires_in_sec=0)

        with respx.mock(assert_all_called=True) as mock_router:
            mock_router.post(f"{BASE_URL}/storage/v1/object/brief-audio/err.mp3").mock(
                return_value=httpx.Response(500, text="boom")
            )
            mock_router.post(f"{BASE_URL}/storage/v1/object/sign/brief-audio/abs.mp3").mock(
                return_value=httpx.Response(
                    200, json={"signedURL": "https://cdn.example/signed.mp3"}
                )
            )
            mock_router.post(f"{BASE_URL}/storage/v1/object/sign/brief-audio/prefixed.mp3").mock(
                return_value=httpx.Response(
                    200, json={"signedUrl": "/storage/v1/object/sign/brief-audio/prefixed.mp3?t=1"}
                )
            )
            mock_router.post(f"{BASE_URL}/storage/v1/object/sign/brief-audio/bad.mp3").mock(
                return_value=httpx.Response(200, json={"unexpected": True})
            )
            mock_router.post(f"{BASE_URL}/storage/v1/object/sign/brief-audio/fail.mp3").mock(
                return_value=httpx.Response(404, text="not found")
            )
            mock_router.delete(f"{BASE_URL}/storage/v1/object/brief-audio/fail.mp3").mock(
                return_value=httpx.Response(404, text="not found")
            )

            with pytest.raises(StorageError, match="HTTP 500"):
                await storage.upload_mp3("err.mp3", FAKE_MP3)

            assert await storage.get_playback_url("abs.mp3") == "https://cdn.example/signed.mp3"
            assert (
                await storage.get_playback_url("prefixed.mp3", expires_in_sec=60)
                == f"{BASE_URL}/storage/v1/object/sign/brief-audio/prefixed.mp3?t=1"
            )

            with pytest.raises(StorageError, match="Unexpected sign response"):
                await storage.get_playback_url("bad.mp3")
            with pytest.raises(StorageError, match="HTTP 404"):
                await storage.get_playback_url("fail.mp3")
            with pytest.raises(StorageError, match="HTTP 404"):
                await storage.delete_object("fail.mp3")


@pytest.mark.asyncio
async def test_live_supabase_storage_upload_and_signed_download() -> None:
    """Live round-trip against local/staging Supabase brief-audio bucket (ADR-011)."""
    supabase_url = os.environ.get("SUPABASE_URL")
    service_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
    if not supabase_url or not service_key:
        pytest.skip("Set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY to run live storage check.")

    storage = SupabaseAudioStorage(
        supabase_url=supabase_url,
        service_role_key=service_key,
        bucket="brief-audio",
    )
    test_path = f"test-runs/{uuid4()}/smoke.mp3"

    stored_path = await storage.upload_mp3(test_path, FAKE_MP3)
    assert stored_path == test_path

    try:
        signed_url = await storage.get_playback_url(stored_path, expires_in_sec=120)
        async with httpx.AsyncClient(timeout=10.0) as client:
            download = await client.get(signed_url)
            assert download.status_code == 200
            assert download.content == FAKE_MP3
    finally:
        await storage.delete_object(stored_path)
