"""CLI entry point for the NightWatch Python batch worker (Phase 3, Step 3.3.1).

Supports manual local/cloud runs (`run-once`):
    uv run --directory worker python -m src.cli run-once --config local_m5_default --lang en,fr
    uv run --directory worker python -m src.cli run-once --config local_m5_default \\
        --lang en,fr --output-dir ./tmp_run

When ``--output-dir`` is provided, the CLI executes in dry-run local-disk mode
(writing ``topics.json``, ``localizations.json``, ``provenance.json``, and
``.mp3`` files locally) without touching Supabase, matching Block C in
``docs/VERIFICATION.md``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal, cast
from uuid import uuid4

import httpx
from pydantic import SecretStr

from src.clients.llm_client import OpenAICompatibleLLMClient
from src.clients.tts_client import OpenAICompatibleTTSClient
from src.collector import SourceCollector
from src.config import (
    DEFAULT_PIPELINE_PRESETS,
    LanguageCode,
    NodeId,
    PipelinePresetConfig,
    WorkerSettings,
    resolve_model_preset,
)
from src.pipeline import (
    BriefStatus,
    JobStatus,
    PipelineOrchestrator,
    PipelineRepository,
    PipelineRunResult,
    SupabasePipelineRepository,
    TopicLocalizationRecord,
)
from src.schemas import SelectedTopic
from src.storage import AudioStorage, SupabaseAudioStorage, normalize_object_path

VALID_LANGUAGES: tuple[LanguageCode, ...] = ("en", "fr")


class LocalDiskAudioStorage:
    """Dry-run ``AudioStorage`` backend storing MP3 artifacts on local disk."""

    def __init__(self, output_dir: Path) -> None:
        self._audio_root = output_dir / "audio"
        self._audio_root.mkdir(parents=True, exist_ok=True)

    async def upload_mp3(self, object_path: str, audio_bytes: bytes) -> str:
        normalized = normalize_object_path(object_path)
        if not audio_bytes:
            raise ValueError("audio_bytes must not be empty")
        dest = self._audio_root / normalized
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(audio_bytes)
        return normalized

    async def get_playback_url(self, object_path: str, expires_in_sec: int | None = None) -> str:
        _ = expires_in_sec
        normalized = normalize_object_path(object_path)
        return (self._audio_root / normalized).resolve().as_uri()


class LocalDiskPipelineRepository:
    """Dry-run ``PipelineRepository`` dumping Block C JSON artifacts to disk."""

    def __init__(self, output_dir: Path) -> None:
        self._output_dir = output_dir
        self._output_dir.mkdir(parents=True, exist_ok=True)
        self._job_history: list[dict[str, Any]] = []
        self._topics: list[dict[str, Any]] = []
        self._localizations: list[dict[str, Any]] = []
        self._brief_id = f"dry-run-{uuid4().hex[:8]}"

    def _write_json(self, filename: str, payload: Any) -> None:
        dest = self._output_dir / filename
        dest.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    async def update_job_status(
        self,
        job_id: str,
        status: JobStatus,
        *,
        brief_id: str | None = None,
        error_message: str | None = None,
    ) -> None:
        self._job_history.append(
            {
                "job_id": job_id,
                "status": status,
                "brief_id": brief_id,
                "error_message": error_message,
                "timestamp": datetime.now(UTC).isoformat(),
            }
        )
        self._write_json("job_status.json", self._job_history)

    async def find_ready_brief_for_date(
        self,
        brief_date: date,
        *,
        theme: str = "ai",
    ) -> str | None:
        _ = (brief_date, theme)
        return None

    async def create_brief(
        self,
        *,
        brief_date: date,
        theme: str,
        run_provenance: dict[str, Any],
    ) -> str:
        self._write_json(
            "provenance.json",
            {
                "brief_id": self._brief_id,
                "brief_date": brief_date.isoformat(),
                "theme": theme,
                "status": "generating",
                "run_provenance": run_provenance,
            },
        )
        return self._brief_id

    async def update_brief(
        self,
        brief_id: str,
        *,
        status: BriefStatus,
        run_provenance: dict[str, Any],
    ) -> None:
        self._write_json(
            "provenance.json",
            {
                "brief_id": brief_id,
                "status": status,
                "run_provenance": run_provenance,
            },
        )

    async def insert_topics(
        self,
        brief_id: str,
        topics: Sequence[SelectedTopic],
    ) -> list[str]:
        topic_ids: list[str] = []
        for topic in topics:
            tid = f"topic-{topic.position}"
            topic_ids.append(tid)
            self._topics.append(
                {
                    "id": tid,
                    "brief_id": brief_id,
                    **topic.model_dump(mode="json"),
                }
            )
        self._write_json("topics.json", self._topics)
        return topic_ids

    async def insert_topic_localizations(
        self,
        records: Sequence[TopicLocalizationRecord],
    ) -> None:
        self._localizations.extend(rec.to_db_row() for rec in records)
        self._write_json("localizations.json", self._localizations)


def parse_languages_arg(raw: str) -> tuple[LanguageCode, ...]:
    """Parse a comma-separated language list like ``en,fr`` into validated codes."""
    parts = [item.strip().lower() for item in raw.split(",") if item.strip()]
    if not parts:
        raise ValueError("At least one language must be specified (en, fr).")
    parsed: list[LanguageCode] = []
    for part in parts:
        if part == "en":
            lang: LanguageCode = "en"
        elif part == "fr":
            lang = "fr"
        else:
            raise ValueError(f"Unsupported language {part!r}. Allowed values: en, fr.")
        if lang not in parsed:
            parsed.append(lang)
    return tuple(parsed)


def parse_date_arg(raw: str | None) -> date:
    """Parse an ISO YYYY-MM-DD date string or default to today UTC."""
    if raw is None or not raw.strip():
        return datetime.now(UTC).date()
    return date.fromisoformat(raw.strip())


def resolve_pipeline_config(
    config_name: str,
    *,
    languages: tuple[LanguageCode, ...] | None = None,
    pregenerate_deep_dives: bool | None = None,
) -> PipelinePresetConfig:
    """Resolve a named preset and apply optional CLI overrides."""
    if config_name not in DEFAULT_PIPELINE_PRESETS:
        known = ", ".join(sorted(DEFAULT_PIPELINE_PRESETS))
        raise KeyError(f"Unknown pipeline config {config_name!r}. Available presets: {known}")
    base = DEFAULT_PIPELINE_PRESETS[config_name]
    return PipelinePresetConfig(
        name=base.name,
        target_node=base.target_node,
        llm_preset=base.llm_preset,
        prompt_preset_id=base.prompt_preset_id,
        tts_config=base.tts_config,
        enabled_languages=languages if languages is not None else base.enabled_languages,
        pregenerate_deep_dives=(
            base.pregenerate_deep_dives
            if pregenerate_deep_dives is None
            else pregenerate_deep_dives
        ),
        live_model=base.live_model,
        live_google_search_enabled=base.live_google_search_enabled,
    )


def load_settings_for_cli(*, dry_run: bool) -> WorkerSettings:
    """Load ``WorkerSettings`` from env/.env; allow missing Supabase creds in dry-run."""
    if not dry_run:
        return WorkerSettings()  # type: ignore[call-arg]

    node_env = os.environ.get("NODE_ID", "m4").strip().lower()
    node_id: NodeId = cast(NodeId, node_env) if node_env in {"m5", "m4", "cloud"} else "m4"
    gemini_raw = os.environ.get("GEMINI_API_KEY")
    openai_raw = os.environ.get("OPENAI_API_KEY")
    return WorkerSettings(
        _env_file=None,  # type: ignore[call-arg]
        supabase_url=os.environ.get("SUPABASE_URL", "http://127.0.0.1:54321"),
        supabase_service_role_key=SecretStr(
            os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "dry-run-placeholder")
        ),
        supabase_audio_bucket=os.environ.get("SUPABASE_AUDIO_BUCKET", "brief-audio"),
        node_id=node_id,
        local_mlx_base_url=os.environ.get("LOCAL_MLX_BASE_URL", "http://127.0.0.1:8000/v1"),
        local_mlx_api_key=SecretStr(os.environ.get("LOCAL_MLX_API_KEY", "not-needed")),
        gemini_api_key=SecretStr(gemini_raw) if gemini_raw else None,
        openai_api_key=SecretStr(openai_raw) if openai_raw else None,
    )


def build_orchestrator(
    settings: WorkerSettings,
    config: PipelinePresetConfig,
    *,
    output_dir: Path | None = None,
    http_client: httpx.AsyncClient | None = None,
    collector: SourceCollector | None = None,
) -> PipelineOrchestrator:
    """Construct a wired ``PipelineOrchestrator`` for Supabase or local dry-run."""
    model_preset = resolve_model_preset(config.llm_preset)

    repo: PipelineRepository
    storage: AudioStorage
    if output_dir is not None:
        repo = LocalDiskPipelineRepository(output_dir)
        storage = LocalDiskAudioStorage(output_dir)
    else:
        repo = SupabasePipelineRepository(
            supabase_url=settings.supabase_url,
            service_role_key=settings.supabase_service_role_key.get_secret_value(),
            client=http_client,
        )
        storage = SupabaseAudioStorage(
            supabase_url=settings.supabase_url,
            service_role_key=settings.supabase_service_role_key.get_secret_value(),
            bucket=settings.supabase_audio_bucket,
            default_signed_url_ttl_sec=settings.signed_url_ttl_sec,
            client=http_client,
        )

    llm_client = OpenAICompatibleLLMClient.from_preset(settings, model_preset, client=http_client)
    tts_clients: dict[LanguageCode, OpenAICompatibleTTSClient] = {
        lang: OpenAICompatibleTTSClient.from_tts_config(
            settings,
            config.tts_config[lang],
            client=http_client,
        )
        for lang in config.enabled_languages
    }
    return PipelineOrchestrator(
        settings=settings,
        config=config,
        repository=repo,
        storage=storage,
        collector=collector if collector is not None else SourceCollector(client=http_client),
        llm_client=llm_client,
        tts_clients=tts_clients,
    )


async def run_once_command(
    *,
    config_name: str,
    languages: tuple[LanguageCode, ...],
    brief_date: date,
    output_dir: Path | None = None,
    force: bool = False,
    job_type: Literal["daily_brief", "manual_brief"] = "manual_brief",
    pregenerate_deep_dives: bool | None = None,
    settings: WorkerSettings | None = None,
    http_client: httpx.AsyncClient | None = None,
    collector: SourceCollector | None = None,
) -> PipelineRunResult:
    """Execute a single pipeline run via CLI options."""
    resolved_settings = (
        settings if settings is not None else load_settings_for_cli(dry_run=output_dir is not None)
    )
    config = resolve_pipeline_config(
        config_name,
        languages=languages,
        pregenerate_deep_dives=pregenerate_deep_dives,
    )
    orchestrator = build_orchestrator(
        resolved_settings,
        config,
        output_dir=output_dir,
        http_client=http_client,
        collector=collector,
    )
    return await orchestrator.run(
        job_type=job_type,
        brief_date=brief_date,
        force=force,
    )


def build_parser() -> argparse.ArgumentParser:
    """Create the top-level NightWatch worker CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="nightwatch-worker",
        description="NightWatch Audio Tech-Watch Python batch worker CLI.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_once = subparsers.add_parser(
        "run-once",
        help="Execute a single brief generation run (optionally dry-run to local disk).",
    )
    run_once.add_argument(
        "--config",
        required=True,
        choices=sorted(DEFAULT_PIPELINE_PRESETS),
        help="Pipeline preset name (e.g., local_m5_default, local_m4_fast, cloud_benchmark).",
    )
    run_once.add_argument(
        "--lang",
        default="en,fr",
        help="Comma-separated languages to generate (default: en,fr).",
    )
    run_once.add_argument(
        "--date",
        default=None,
        help="Target brief date in YYYY-MM-DD (default: today UTC).",
    )
    run_once.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Dry-run directory to write JSON/MP3 artifacts instead of Supabase.",
    )
    run_once.add_argument(
        "--force",
        action="store_true",
        help="Regenerate even if a daily_brief already exists for the target date.",
    )
    run_once.add_argument(
        "--no-deep-dives",
        action="store_true",
        help="Skip deep-dive script and audio pre-generation for this run.",
    )
    run_once.add_argument(
        "--job-type",
        choices=("daily_brief", "manual_brief"),
        default="manual_brief",
        help="Job type semantics for idempotency checks (default: manual_brief).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Parse arguments, dispatch the chosen subcommand, and return exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "run-once":
            languages = parse_languages_arg(args.lang)
            target_date = parse_date_arg(args.date)
            pregen = False if args.no_deep_dives else None
            result = asyncio.run(
                run_once_command(
                    config_name=args.config,
                    languages=languages,
                    brief_date=target_date,
                    output_dir=args.output_dir,
                    force=args.force,
                    job_type=args.job_type,
                    pregenerate_deep_dives=pregen,
                )
            )
            print(
                f"[nightwatch] Run {result.status} — brief_id={result.brief_id} "
                f"date={result.brief_date.isoformat()} skipped={result.skipped} "
                f"topics={len(result.topic_ids)} localizations={result.localizations_written}"
            )
            return 0
    except Exception as exc:  # noqa: BLE001
        print(f"[nightwatch] ERROR: {exc}", file=sys.stderr)
        return 1

    return 1  # pragma: no cover


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
