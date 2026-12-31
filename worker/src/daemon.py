"""Polling worker daemon for local Apple Silicon Macs (Phase 3, Step 3.3.2).

Zero inbound internet traffic (ADR-002):
- Polls Supabase RPC ``claim_pipeline_job`` every 15 seconds (``FOR UPDATE SKIP LOCKED``).
- Sends periodic ``heartbeat_at`` updates while long-running inference/TTS executes so
  stale-job reclaim (>10 min) never triggers on an active run.
- Handles ``SIGTERM`` / ``SIGINT`` gracefully: stops claiming new jobs, finishes the
  currently running job (if any), and exits cleanly with status 0.

Run directly or via ``worker/scripts/com.nightwatch.worker.plist.template`` (``caffeinate -i``):
    uv run --directory worker python -m src.daemon --poll-interval 15
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import signal
import sys
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, cast

import httpx

from src.cli import build_orchestrator
from src.config import (
    DEFAULT_PIPELINE_PRESETS,
    LanguageCode,
    PipelinePresetConfig,
    TargetNode,
    TTSLanguageConfig,
    WorkerSettings,
)
from src.pipeline import JobType, PipelineError

LOGGER = logging.getLogger("nightwatch.daemon")

DEFAULT_POLL_INTERVAL_SEC = 15.0
DEFAULT_HEARTBEAT_INTERVAL_SEC = 60.0


@dataclass(frozen=True)
class ClaimedJob:
    """Row returned by Postgres RPC ``public.claim_pipeline_job``."""

    job_id: str
    job_type: JobType
    target_node: str
    config_snapshot: dict[str, Any]


def _service_headers(settings: WorkerSettings) -> dict[str, str]:
    key = settings.supabase_service_role_key.get_secret_value()
    return {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }


async def claim_next_job(
    settings: WorkerSettings,
    *,
    client: httpx.AsyncClient | None = None,
) -> ClaimedJob | None:
    """Atomically claim one eligible job via ``claim_pipeline_job`` RPC."""
    url = f"{settings.supabase_url}/rest/v1/rpc/claim_pipeline_job"
    payload = {
        "p_node_id": settings.node_id,
        "p_node_capabilities": settings.node_capabilities,
    }
    headers = _service_headers(settings)

    if client is not None:
        resp = await client.post(url, headers=headers, json=payload)
    else:
        async with httpx.AsyncClient(timeout=30.0) as local_client:
            resp = await local_client.post(url, headers=headers, json=payload)

    if resp.status_code != 200:
        raise PipelineError(
            f"claim_pipeline_job RPC failed (HTTP {resp.status_code}): {resp.text[:300]}"
        )
    rows = resp.json()
    if not isinstance(rows, list) or not rows:
        return None
    row = rows[0]
    if not isinstance(row, dict) or not isinstance(row.get("id"), str):
        raise PipelineError(f"Malformed claim_pipeline_job response row: {row!r}")
    raw_job_type = str(row.get("job_type", "daily_brief"))
    job_type: JobType = (
        cast(JobType, raw_job_type)
        if raw_job_type in {"daily_brief", "manual_brief", "on_demand_deep_dive"}
        else "daily_brief"
    )
    raw_snapshot = row.get("config_snapshot")
    snapshot = raw_snapshot if isinstance(raw_snapshot, dict) else {}
    return ClaimedJob(
        job_id=row["id"],
        job_type=job_type,
        target_node=str(row.get("target_node", "any_local")),
        config_snapshot=snapshot,
    )


async def send_heartbeat(
    settings: WorkerSettings,
    job_id: str,
    *,
    client: httpx.AsyncClient | None = None,
) -> None:
    """Update ``pipeline_jobs.heartbeat_at`` for an actively executing job."""
    url = f"{settings.supabase_url}/rest/v1/pipeline_jobs"
    headers = _service_headers(settings)
    params = {"id": f"eq.{job_id}"}
    payload = {"heartbeat_at": datetime.now(UTC).isoformat()}

    if client is not None:
        resp = await client.patch(url, params=params, headers=headers, json=payload)
    else:
        async with httpx.AsyncClient(timeout=15.0) as local_client:
            resp = await local_client.patch(url, params=params, headers=headers, json=payload)

    if resp.status_code not in {200, 204}:
        raise PipelineError(
            f"Heartbeat update failed for job {job_id!r} (HTTP {resp.status_code}): "
            f"{resp.text[:200]}"
        )


def config_from_snapshot(
    snapshot: Mapping[str, Any],
    *,
    node_id: str = "m4",
) -> PipelinePresetConfig:
    """Build a ``PipelinePresetConfig`` from ``pipeline_jobs.config_snapshot``."""
    default_name = (
        "cloud_benchmark"
        if node_id == "cloud"
        else ("local_m5_default" if node_id == "m5" else "local_m4_fast")
    )
    requested_name = str(snapshot.get("name") or default_name)
    base = DEFAULT_PIPELINE_PRESETS.get(requested_name, DEFAULT_PIPELINE_PRESETS[default_name])

    if not snapshot:
        return base

    raw_target = str(snapshot.get("target_node") or base.target_node)
    target_node: TargetNode = (
        cast(TargetNode, raw_target)
        if raw_target in {"any_local", "m5", "m4", "cloud"}
        else base.target_node
    )

    tts_config = dict(base.tts_config)
    raw_tts = snapshot.get("tts_config_json")
    if isinstance(raw_tts, dict):
        for lang_key in ("en", "fr"):
            lang: LanguageCode = "en" if lang_key == "en" else "fr"
            entry = raw_tts.get(lang_key)
            if isinstance(entry, dict) and {"provider", "model", "voice"} <= set(entry):
                tts_config[lang] = TTSLanguageConfig(
                    provider=entry["provider"],
                    model=str(entry["model"]),
                    voice=str(entry["voice"]),
                )

    raw_langs = snapshot.get("enabled_languages")
    enabled_languages: tuple[LanguageCode, ...] = base.enabled_languages
    if isinstance(raw_langs, list):
        filtered: list[LanguageCode] = []
        for item in raw_langs:
            if item == "en" and "en" not in filtered:
                filtered.append("en")
            elif item == "fr" and "fr" not in filtered:
                filtered.append("fr")
        if filtered:
            enabled_languages = tuple(filtered)

    raw_live_model = str(snapshot.get("live_model") or base.live_model)
    live_model: Literal["gemini-4-live", "gemini-3.8-live"] = (
        "gemini-3.8-live" if raw_live_model == "gemini-3.8-live" else "gemini-4-live"
    )

    return PipelinePresetConfig(
        name=requested_name,
        target_node=target_node,
        llm_preset=str(snapshot.get("llm_preset") or base.llm_preset),
        prompt_preset_id=str(snapshot.get("prompt_preset_id") or base.prompt_preset_id),
        tts_config=tts_config,
        enabled_languages=enabled_languages,
        pregenerate_deep_dives=bool(
            snapshot.get("pregenerate_deep_dives", base.pregenerate_deep_dives)
        ),
        live_model=live_model,
        live_google_search_enabled=bool(
            snapshot.get("live_google_search_enabled", base.live_google_search_enabled)
        ),
    )


async def execute_claimed_job(settings: WorkerSettings, job: ClaimedJob) -> None:
    """Execute a claimed job through ``PipelineOrchestrator``."""
    config = config_from_snapshot(job.config_snapshot, node_id=settings.node_id)
    orchestrator = build_orchestrator(settings, config)
    await orchestrator.run(job_id=job.job_id, job_type=job.job_type)


ClaimFn = Callable[[], Awaitable[ClaimedJob | None]]
HeartbeatFn = Callable[[str], Awaitable[None]]
RunJobFn = Callable[[ClaimedJob], Awaitable[None]]


class WorkerDaemon:
    """Long-running polling daemon with heartbeats and graceful shutdown."""

    def __init__(
        self,
        settings: WorkerSettings,
        *,
        poll_interval_sec: float = DEFAULT_POLL_INTERVAL_SEC,
        heartbeat_interval_sec: float = DEFAULT_HEARTBEAT_INTERVAL_SEC,
        claim_fn: ClaimFn | None = None,
        heartbeat_fn: HeartbeatFn | None = None,
        run_job_fn: RunJobFn | None = None,
    ) -> None:
        if poll_interval_sec <= 0:
            raise ValueError("poll_interval_sec must be > 0")
        if heartbeat_interval_sec <= 0:
            raise ValueError("heartbeat_interval_sec must be > 0")

        self._settings = settings
        self._poll_interval_sec = poll_interval_sec
        self._heartbeat_interval_sec = heartbeat_interval_sec
        self._stop_event = asyncio.Event()

        self._claim_fn: ClaimFn = claim_fn or (lambda: claim_next_job(self._settings))
        self._heartbeat_fn: HeartbeatFn = heartbeat_fn or (
            lambda job_id: send_heartbeat(self._settings, job_id)
        )
        self._run_job_fn: RunJobFn = run_job_fn or (
            lambda job: execute_claimed_job(self._settings, job)
        )

    @property
    def stop_requested(self) -> bool:
        """Return True once graceful shutdown has been triggered."""
        return self._stop_event.is_set()

    def request_stop(self) -> None:
        """Signal the daemon to finish any in-flight job and exit."""
        self._stop_event.set()

    def install_signal_handlers(self) -> None:
        """Register SIGTERM and SIGINT handlers on the running event loop."""
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            with contextlib.suppress(NotImplementedError):
                loop.add_signal_handler(sig, self.request_stop)

    async def _heartbeat_loop(self, job_id: str, done_event: asyncio.Event) -> None:
        while not done_event.is_set():
            try:
                await asyncio.wait_for(
                    done_event.wait(),
                    timeout=self._heartbeat_interval_sec,
                )
                return
            except TimeoutError:
                pass
            try:
                await self._heartbeat_fn(job_id)
            except Exception as exc:  # noqa: BLE001
                LOGGER.warning("Heartbeat failed for job %s: %s", job_id, exc)

    async def poll_once(self) -> bool:
        """Claim and execute at most one queued job. Returns True if a job ran."""
        job = await self._claim_fn()
        if job is None:
            return False

        LOGGER.info(
            "Claimed job id=%s type=%s target=%s on node=%s",
            job.job_id,
            job.job_type,
            job.target_node,
            self._settings.node_id,
        )
        done_event = asyncio.Event()
        hb_task = asyncio.create_task(self._heartbeat_loop(job.job_id, done_event))
        try:
            await self._run_job_fn(job)
            LOGGER.info("Completed job id=%s", job.job_id)
        except Exception as exc:  # noqa: BLE001
            LOGGER.exception("Job id=%s failed: %s", job.job_id, exc)
        finally:
            done_event.set()
            hb_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await hb_task
        return True

    async def run_forever(self, *, max_cycles: int | None = None) -> int:
        """Poll repeatedly until ``request_stop()`` is called or ``max_cycles`` elapses."""
        cycles = 0
        jobs_processed = 0
        while not self._stop_event.is_set():
            if max_cycles is not None and cycles >= max_cycles:
                break
            cycles += 1
            try:
                ran_job = await self.poll_once()
                if ran_job:
                    jobs_processed += 1
            except Exception as exc:  # noqa: BLE001
                LOGGER.exception("Daemon poll cycle error: %s", exc)

            if self._stop_event.is_set():
                break
            if max_cycles is not None and cycles >= max_cycles:
                break
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=self._poll_interval_sec,
                )
            except TimeoutError:
                continue
        return jobs_processed


def build_parser() -> argparse.ArgumentParser:
    """Create CLI parser for the NightWatch polling daemon."""
    parser = argparse.ArgumentParser(
        prog="nightwatch-daemon",
        description="NightWatch local Mac polling daemon (zero inbound traffic).",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=DEFAULT_POLL_INTERVAL_SEC,
        help="Seconds between claim_pipeline_job polls (default: 15).",
    )
    parser.add_argument(
        "--heartbeat-interval",
        type=float,
        default=DEFAULT_HEARTBEAT_INTERVAL_SEC,
        help="Seconds between heartbeat_at updates during job execution (default: 60).",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run exactly one poll cycle and exit.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Start the polling daemon until SIGTERM/SIGINT (or single poll with ``--once``)."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    args = build_parser().parse_args(argv)
    try:
        settings = WorkerSettings()  # type: ignore[call-arg]
    except Exception as exc:  # noqa: BLE001
        print(f"[nightwatch-daemon] ERROR: {exc}", file=sys.stderr)
        return 1

    async def _run() -> int:
        daemon = WorkerDaemon(
            settings,
            poll_interval_sec=args.poll_interval,
            heartbeat_interval_sec=args.heartbeat_interval,
        )
        daemon.install_signal_handlers()
        if args.once:
            await daemon.poll_once()
            return 0
        await daemon.run_forever()
        return 0

    return asyncio.run(_run())


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
