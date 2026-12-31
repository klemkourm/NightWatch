"""Unit tests for worker/src/daemon.py (Phase 3, Step 3.3.2)."""

from __future__ import annotations

import asyncio

import httpx
import pytest
import respx
from pydantic import SecretStr
from src.config import WorkerSettings
from src.daemon import (
    ClaimedJob,
    WorkerDaemon,
    claim_next_job,
    config_from_snapshot,
    send_heartbeat,
)
from src.pipeline import PipelineError

SUPABASE_BASE = "https://example.supabase.co"


def _settings(node_id: str = "m4") -> WorkerSettings:
    return WorkerSettings(
        _env_file=None,  # type: ignore[call-arg]
        supabase_url=SUPABASE_BASE,
        supabase_service_role_key=SecretStr("service-role-key"),
        node_id=node_id,  # type: ignore[arg-type]
    )


@pytest.mark.asyncio
async def test_claim_next_job_and_send_heartbeat_contracts() -> None:
    settings = _settings("m5")

    with respx.mock(assert_all_called=True) as router:
        router.post(f"{SUPABASE_BASE}/rest/v1/rpc/claim_pipeline_job").mock(
            side_effect=[
                httpx.Response(200, json=[]),
                httpx.Response(
                    200,
                    json=[
                        {
                            "id": "job-123",
                            "job_type": "manual_brief",
                            "target_node": "m5",
                            "config_snapshot": {"name": "local_m5_default"},
                        }
                    ],
                ),
                httpx.Response(500, text="rpc down"),
            ]
        )
        router.patch(f"{SUPABASE_BASE}/rest/v1/pipeline_jobs").mock(
            side_effect=[
                httpx.Response(204),
                httpx.Response(500, text="hb down"),
            ]
        )

        assert await claim_next_job(settings) is None
        claimed = await claim_next_job(settings)
        assert claimed is not None
        assert claimed.job_id == "job-123"
        assert claimed.job_type == "manual_brief"
        assert claimed.target_node == "m5"

        with pytest.raises(PipelineError, match="HTTP 500"):
            await claim_next_job(settings)

        await send_heartbeat(settings, "job-123")
        with pytest.raises(PipelineError, match="Heartbeat update failed"):
            await send_heartbeat(settings, "job-123")


def test_config_from_snapshot_defaults_and_overrides() -> None:
    fallback_m4 = config_from_snapshot({}, node_id="m4")
    assert fallback_m4.name == "local_m4_fast"

    fallback_cloud = config_from_snapshot({}, node_id="cloud")
    assert fallback_cloud.name == "cloud_benchmark"
    assert fallback_cloud.pregenerate_deep_dives is False

    custom = config_from_snapshot(
        {
            "name": "local_m5_default",
            "target_node": "m5",
            "llm_preset": "mlx-community/Qwen3.5-27B-MLX-4bit",
            "prompt_preset_id": "v1_analytical_tech",
            "enabled_languages": ["fr"],
            "pregenerate_deep_dives": False,
            "live_model": "gemini-3.8-live",
            "live_google_search_enabled": True,
            "tts_config_json": {
                "fr": {"provider": "vllm_mlx", "model": "chatterbox", "voice": "alt"}
            },
        },
        node_id="m5",
    )
    assert custom.prompt_preset_id == "v1_analytical_tech"
    assert custom.enabled_languages == ("fr",)
    assert custom.pregenerate_deep_dives is False
    assert custom.live_model == "gemini-3.8-live"
    assert custom.live_google_search_enabled is True
    assert custom.tts_config["fr"].voice == "alt"


@pytest.mark.asyncio
async def test_worker_daemon_heartbeats_and_graceful_stop() -> None:
    settings = _settings("m4")
    with pytest.raises(ValueError, match="poll_interval_sec"):
        WorkerDaemon(settings, poll_interval_sec=0)
    with pytest.raises(ValueError, match="heartbeat_interval_sec"):
        WorkerDaemon(settings, heartbeat_interval_sec=0)

    job = ClaimedJob(
        job_id="job-hb",
        job_type="daily_brief",
        target_node="any_local",
        config_snapshot={},
    )
    heartbeats: list[str] = []
    ran: list[str] = []

    async def fake_claim() -> ClaimedJob | None:
        return job if not ran else None

    async def fake_hb(job_id: str) -> None:
        heartbeats.append(job_id)

    async def fake_run(claimed: ClaimedJob) -> None:
        ran.append(claimed.job_id)
        await asyncio.sleep(0.08)

    daemon = WorkerDaemon(
        settings,
        poll_interval_sec=0.05,
        heartbeat_interval_sec=0.02,
        claim_fn=fake_claim,
        heartbeat_fn=fake_hb,
        run_job_fn=fake_run,
    )
    processed = await daemon.run_forever(max_cycles=2)
    assert processed == 1
    assert ran == ["job-hb"]
    assert len(heartbeats) >= 1

    # Graceful shutdown via request_stop()
    daemon.request_stop()
    assert daemon.stop_requested is True
    assert await daemon.run_forever() == 0
