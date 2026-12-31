"""Unit & dry-run tests for worker/src/cli.py (Phase 3, Step 3.3.1)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
import respx
from pydantic import SecretStr
from src.cli import (
    LocalDiskAudioStorage,
    LocalDiskPipelineRepository,
    load_settings_for_cli,
    main,
    parse_date_arg,
    parse_languages_arg,
    resolve_pipeline_config,
    run_once_command,
)
from src.collector import CollectionResult, SourceCollector
from src.config import WorkerSettings
from src.schemas import RawArticle
from src.storage import AudioStorage

MLX_BASE = "http://127.0.0.1:8000/v1"
VALID_MP3 = (b"\xff\xfb\x90\x00" + b"\x00" * 413) * 8


def _sample_articles() -> list[RawArticle]:
    return [
        RawArticle(
            source_name="OpenAI",
            source_url="https://openai.com/news/cli-test",
            title="CLI Test Model Release",
            published_at=datetime(2026, 12, 31, 4, 0, tzinfo=UTC),
            raw_excerpt="Fast quantized inference for local Apple Silicon nodes.",
            full_text="Detailed architectural notes for deep dive generation.",
            feed_category="lab_rss",
        )
    ]


def _llm_handler(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.read().decode("utf-8"))
    schema_name = body["response_format"]["json_schema"]["name"]
    user_msg = body["messages"][1]["content"]
    lang = "fr" if "Language: French" in user_msg else "en"

    payload: dict[str, Any]
    if schema_name == "signal_selection_output":
        payload = {
            "topics": [
                {
                    "position": 1,
                    "working_title": "CLI Test Model Release",
                    "sub_theme": "inference",
                    "impact_score": 8,
                    "source_url": "https://openai.com/news/cli-test",
                    "source_name": "OpenAI",
                    "raw_excerpt": "Fast quantized inference for local Apple Silicon nodes.",
                    "key_facts": ["Lower memory bandwidth"],
                }
            ]
        }
    elif schema_name == "oral_script_output":
        payload = {
            "language": lang,
            "title": f"CLI Title ({lang})",
            "script_text": (
                "Good morning. Local quantized inference keeps latency low on Mac nodes."
            ),
        }
    else:
        payload = {
            "language": lang,
            "deep_dive_script": "Under the hood, block quantization cuts memory traffic sharply.",
        }

    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": json.dumps(payload)}}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 40},
        },
    )


def test_parse_helpers_and_config_resolution() -> None:
    assert parse_languages_arg("en, fr, en") == ("en", "fr")
    assert parse_languages_arg("FR") == ("fr",)
    with pytest.raises(ValueError, match="At least one language"):
        parse_languages_arg(" , ")
    with pytest.raises(ValueError, match="Unsupported language"):
        parse_languages_arg("es")

    assert parse_date_arg("2026-12-31") == date(2026, 12, 31)
    assert parse_date_arg(None) == datetime.now(UTC).date()

    cfg = resolve_pipeline_config(
        "local_m5_default",
        languages=("en",),
        pregenerate_deep_dives=False,
    )
    assert cfg.enabled_languages == ("en",)
    assert cfg.pregenerate_deep_dives is False
    with pytest.raises(KeyError, match="Unknown pipeline config"):
        resolve_pipeline_config("does_not_exist")


@pytest.mark.asyncio
async def test_local_disk_storage_and_repository_roundtrip(tmp_path: Path) -> None:
    storage = LocalDiskAudioStorage(tmp_path)
    assert isinstance(storage, AudioStorage)
    stored = await storage.upload_mp3("/2026-12-31/b1/t1/en.mp3", VALID_MP3)
    assert stored == "2026-12-31/b1/t1/en.mp3"
    uri = await storage.get_playback_url(stored)
    assert uri.startswith("file://")
    with pytest.raises(ValueError, match="empty"):
        await storage.upload_mp3("a.mp3", b"")

    repo = LocalDiskPipelineRepository(tmp_path)
    assert await repo.find_ready_brief_for_date(date(2026, 12, 31)) is None
    await repo.update_job_status("j1", "collecting")
    assert (tmp_path / "job_status.json").exists()


@pytest.mark.asyncio
async def test_run_once_dry_run_writes_block_c_artifacts(tmp_path: Path) -> None:
    articles = _sample_articles()
    collector = SourceCollector(include_hackernews=False, rss_feeds=())
    collector.collect = AsyncMock(  # type: ignore[method-assign]
        return_value=CollectionResult(
            articles=articles,
            raw_candidates=1,
            deduplicated_candidates=1,
        )
    )
    settings = WorkerSettings(
        _env_file=None,  # type: ignore[call-arg]
        supabase_url="http://127.0.0.1:54321",
        supabase_service_role_key=SecretStr("dry-run"),
        node_id="m4",
        local_mlx_base_url=MLX_BASE,
    )

    with respx.mock(assert_all_called=False) as router:
        router.post(f"{MLX_BASE}/chat/completions").mock(side_effect=_llm_handler)
        router.post(f"{MLX_BASE}/audio/speech").mock(
            return_value=httpx.Response(200, content=VALID_MP3)
        )
        async with httpx.AsyncClient() as http_client:
            result = await run_once_command(
                config_name="local_m4_fast",
                languages=("en", "fr"),
                brief_date=date(2026, 12, 31),
                output_dir=tmp_path,
                settings=settings,
                http_client=http_client,
                collector=collector,
            )

    assert result.status == "ready"
    assert result.localizations_written == 2
    assert (tmp_path / "topics.json").exists()
    assert (tmp_path / "localizations.json").exists()
    assert (tmp_path / "provenance.json").exists()
    audio_files = list((tmp_path / "audio").rglob("*.mp3"))
    assert len(audio_files) == 4  # 2 main + 2 deep-dive


def test_load_settings_dry_run_and_cli_error_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NODE_ID", "m5")
    settings = load_settings_for_cli(dry_run=True)
    assert settings.node_id == "m5"

    # Invalid language returns exit code 1 cleanly
    exit_code = main(["run-once", "--config", "local_m4_fast", "--lang", "de"])
    assert exit_code == 1
