"""Offline & live E2E integration tests for worker/src/pipeline.py (Phase 3, Step 3.2).

Feeds 20 recorded raw article fixtures through mocked LLM, TTS, and Supabase
PostgREST/Storage endpoints (zero paid API calls in CI) to assert:
- Exact stage transitions on ``pipeline_jobs`` (``collecting`` -> ``ready``)
- DB row structure across ``briefs``, ``topics``, and ``topic_localizations``
- Conditional deep-dive generation (``pregenerate_deep_dives=True`` vs ``False``)
- Complete ``run_provenance`` & ``tts_provenance`` JSONB records
- Idempotency (skip existing ready ``daily_brief`` unless ``manual_brief`` or ``force=True``)
- Failure rollback (``status='failed'`` + ``error_message``)

When ``SUPABASE_URL`` and ``SUPABASE_SERVICE_ROLE_KEY`` are set, also runs a
live persistence + ``brief-audio`` Storage round-trip against local Supabase (ADR-011).
"""

from __future__ import annotations

import json
import os
from datetime import UTC, date, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
import respx
from pydantic import SecretStr
from src.clients.llm_client import OpenAICompatibleLLMClient
from src.clients.tts_client import OpenAICompatibleTTSClient
from src.collector import CollectionResult, SourceCollector
from src.config import (
    DEFAULT_PIPELINE_PRESETS,
    LanguageCode,
    PipelinePresetConfig,
    WorkerSettings,
    resolve_model_preset,
)
from src.pipeline import (
    PipelineError,
    PipelineOrchestrator,
    PipelineRepository,
    SupabasePipelineRepository,
)
from src.schemas import RawArticle
from src.storage import SupabaseAudioStorage

SUPABASE_BASE = "https://example.supabase.co"
MLX_BASE = "http://127.0.0.1:8000/v1"
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/openai"
BRIEF_DATE = date(2026, 12, 31)

# Minimal valid MPEG1 Layer3 frame (128kbps, 44.1kHz, 417 bytes) parsed cleanly by mutagen
_MP3_FRAME_HEADER = b"\xff\xfb\x90\x00"
VALID_MP3_BYTES = (_MP3_FRAME_HEADER + b"\x00" * 413) * 8


def _recorded_20_articles() -> list[RawArticle]:
    """Return 20 deterministic raw AI news fixtures spanning HN, labs, ArXiv, and blogs."""
    base_time = datetime(2026, 12, 31, 4, 0, tzinfo=UTC)
    sources = [
        ("OpenAI", "lab_rss"),
        ("Anthropic", "lab_rss"),
        ("Google DeepMind", "lab_rss"),
        ("Hugging Face", "lab_rss"),
        ("Mistral", "lab_rss"),
        ("ArXiv cs.AI", "arxiv"),
        ("ArXiv cs.CL", "arxiv"),
        ("Simon Willison", "blog"),
        ("HackerNews", "hn"),
    ]
    articles: list[RawArticle] = []
    for idx in range(1, 21):
        source_name, category = sources[(idx - 1) % len(sources)]
        articles.append(
            RawArticle(
                source_name=source_name,
                source_url=f"https://news.example.org/ai/story-{idx}",
                title=f"AI Engineering Breakthrough #{idx}: Quantized Inference Engine",
                published_at=base_time - timedelta(hours=idx),
                raw_excerpt=(
                    f"Technical summary for story {idx}: four-bit block quantization cuts "
                    f"memory bandwidth by {20 + idx} percent on Apple Silicon nodes."
                ),
                full_text=(
                    f"Extended technical report for story {idx}. Architecture uses grouped "
                    f"channel scaling, fused attention kernels, and deterministic KV paging "
                    f"with verified throughput benchmarks and memory trade-offs."
                ),
                feed_category=category,  # type: ignore[arg-type]
            )
        )
    return articles


def _make_settings(*, node_id: str = "m5", gemini_key: str | None = None) -> WorkerSettings:
    return WorkerSettings(
        _env_file=None,  # type: ignore[call-arg]
        supabase_url=SUPABASE_BASE,
        supabase_service_role_key=SecretStr("service-role-secret"),
        node_id=node_id,  # type: ignore[arg-type]
        local_mlx_base_url=MLX_BASE,
        gemini_api_key=SecretStr(gemini_key) if gemini_key else None,
    )


def _llm_envelope(
    payload: dict[str, Any], prompt_toks: int = 100, comp_toks: int = 50
) -> dict[str, Any]:
    return {
        "choices": [{"message": {"content": json.dumps(payload)}}],
        "usage": {"prompt_tokens": prompt_toks, "completion_tokens": comp_toks},
    }


def _capture_json(
    sink: list[dict[str, Any]],
    status: int = 204,
    *,
    is_list: bool = False,
) -> Any:
    def _handler(request: httpx.Request) -> httpx.Response:
        parsed = json.loads(request.read().decode("utf-8"))
        if is_list:
            sink.extend(parsed)
        else:
            sink.append(parsed)
        return httpx.Response(status)

    return _handler


def _capture_path(sink: list[str]) -> Any:
    def _handler(request: httpx.Request) -> httpx.Response:
        sink.append(request.url.path)
        return httpx.Response(200, json={"Key": request.url.path})

    return _handler


def _make_llm_router_handler(articles: list[RawArticle]) -> Any:
    """Dynamic mock for /chat/completions serving Agent 1, Agent 2, and Agent 3."""

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.read().decode("utf-8"))
        schema_name = body["response_format"]["json_schema"]["name"]
        user_msg = body["messages"][1]["content"]

        if schema_name == "signal_selection_output":
            topics = [
                {
                    "position": pos,
                    "working_title": articles[pos - 1].title,
                    "sub_theme": "inference",
                    "impact_score": 10 - pos,
                    "source_url": articles[pos - 1].source_url,
                    "source_name": articles[pos - 1].source_name,
                    "raw_excerpt": articles[pos - 1].raw_excerpt,
                    "key_facts": [f"Verified metric {pos}", f"Benchmark gain {pos}"],
                }
                for pos in range(1, 6)
            ]
            return httpx.Response(200, json=_llm_envelope({"topics": topics}, 500, 200))

        lang = "fr" if "Language: French" in user_msg else "en"
        if schema_name == "oral_script_output":
            text = (
                "Bonjour et bienvenue dans NightWatch. Une nouvelle avancee locale accelere "
                "la quantification quatre bits sur Apple Silicon avec une latence divisee par deux."
                if lang == "fr"
                else "Good morning and welcome to NightWatch. A new local quantization kernel "
                "cuts memory bandwidth in half on Apple Silicon nodes."
            )
            return httpx.Response(
                200,
                json=_llm_envelope(
                    {"language": lang, "title": f"Oral Title ({lang})", "script_text": text},
                    200,
                    80,
                ),
            )

        if schema_name == "deep_dive_output":
            dd_text = (
                "Au niveau architectural, le noyau fusionne la dequantification par bloc avec "
                "le produit matriciel afin de limiter les transferts memoire et garantir un debit "
                "stable malgre la contrainte RAM."
                if lang == "fr"
                else "Under the hood, the kernel fuses block dequantization with matrix multiply "
                "to reduce memory traffic, trading slight calibration overhead for sustained "
                "throughput on constrained unified memory."
            )
            return httpx.Response(
                200,
                json=_llm_envelope({"language": lang, "deep_dive_script": dd_text}, 300, 120),
            )

        raise AssertionError(f"Unexpected schema_name: {schema_name}")

    return handler


def _build_orchestrator(
    *,
    settings: WorkerSettings,
    config: PipelinePresetConfig,
    articles: list[RawArticle],
    http_client: httpx.AsyncClient,
) -> PipelineOrchestrator:
    preset = resolve_model_preset(config.llm_preset)
    collector = SourceCollector(include_hackernews=False, rss_feeds=())
    collector.collect = AsyncMock(  # type: ignore[method-assign]
        return_value=CollectionResult(
            articles=articles,
            source_errors={},
            raw_candidates=len(articles),
            deduplicated_candidates=len(articles),
            extraction_failures=0,
        )
    )
    repo = SupabasePipelineRepository(
        supabase_url=settings.supabase_url,
        service_role_key=settings.supabase_service_role_key.get_secret_value(),
        client=http_client,
    )
    assert isinstance(repo, PipelineRepository)
    storage = SupabaseAudioStorage(
        supabase_url=settings.supabase_url,
        service_role_key=settings.supabase_service_role_key.get_secret_value(),
        bucket=settings.supabase_audio_bucket,
        client=http_client,
    )
    llm_client = OpenAICompatibleLLMClient.from_preset(settings, preset, client=http_client)
    tts_clients: dict[LanguageCode, OpenAICompatibleTTSClient] = {
        lang: OpenAICompatibleTTSClient.from_tts_config(
            settings, config.tts_config[lang], client=http_client
        )
        for lang in config.enabled_languages
    }
    return PipelineOrchestrator(
        settings=settings,
        config=config,
        repository=repo,
        storage=storage,
        collector=collector,
        llm_client=llm_client,
        tts_clients=tts_clients,
    )


@pytest.mark.asyncio
async def test_pipeline_e2e_20_articles_with_pregenerated_deep_dives() -> None:
    """Full offline E2E: 20 fixtures -> 5 topics -> EN+FR brief + deep-dive MP3s + provenance."""
    articles = _recorded_20_articles()
    settings = _make_settings(node_id="m5")
    config = DEFAULT_PIPELINE_PRESETS["local_m5_default"]
    job_id = str(uuid4())
    brief_id = str(uuid4())

    job_transitions: list[tuple[str, str | None]] = []
    inserted_topics: list[dict[str, Any]] = []
    inserted_localizations: list[dict[str, Any]] = []
    brief_updates: list[dict[str, Any]] = []
    uploaded_paths: list[str] = []

    def handle_job_patch(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.read().decode("utf-8"))
        job_transitions.append((body["status"], body.get("brief_id")))
        assert "heartbeat_at" in body
        return httpx.Response(204)

    def handle_topics_insert(request: httpx.Request) -> httpx.Response:
        rows = json.loads(request.read().decode("utf-8"))
        inserted_topics.extend(rows)
        return httpx.Response(
            201,
            json=[{"id": f"topic-{r['position']}", "position": r["position"]} for r in rows],
        )

    def handle_localizations_insert(request: httpx.Request) -> httpx.Response:
        rows = json.loads(request.read().decode("utf-8"))
        inserted_localizations.extend(rows)
        return httpx.Response(201)

    def handle_brief_patch(request: httpx.Request) -> httpx.Response:
        brief_updates.append(json.loads(request.read().decode("utf-8")))
        return httpx.Response(204)

    def handle_upload(request: httpx.Request) -> httpx.Response:
        uploaded_paths.append(request.url.path)
        return httpx.Response(200, json={"Key": request.url.path})

    with respx.mock(assert_all_called=False) as router:
        router.get(f"{SUPABASE_BASE}/rest/v1/briefs").mock(
            return_value=httpx.Response(200, json=[])
        )
        router.patch(f"{SUPABASE_BASE}/rest/v1/pipeline_jobs").mock(side_effect=handle_job_patch)
        router.post(f"{SUPABASE_BASE}/rest/v1/briefs").mock(
            return_value=httpx.Response(201, json=[{"id": brief_id}])
        )
        router.patch(f"{SUPABASE_BASE}/rest/v1/briefs").mock(side_effect=handle_brief_patch)
        router.post(f"{SUPABASE_BASE}/rest/v1/topics").mock(side_effect=handle_topics_insert)
        router.post(f"{SUPABASE_BASE}/rest/v1/topic_localizations").mock(
            side_effect=handle_localizations_insert
        )
        router.post(url__startswith=f"{SUPABASE_BASE}/storage/v1/object/brief-audio/").mock(
            side_effect=handle_upload
        )
        router.post(f"{MLX_BASE}/chat/completions").mock(
            side_effect=_make_llm_router_handler(articles)
        )
        router.post(f"{MLX_BASE}/audio/speech").mock(
            return_value=httpx.Response(200, content=VALID_MP3_BYTES)
        )

        async with httpx.AsyncClient() as http_client:
            orch = _build_orchestrator(
                settings=settings, config=config, articles=articles, http_client=http_client
            )
            result = await orch.run(job_id=job_id, job_type="daily_brief", brief_date=BRIEF_DATE)

    assert result.skipped is False
    assert result.brief_id == brief_id
    assert result.status == "ready"
    assert len(result.topic_ids) == 5
    assert result.localizations_written == 10  # 5 topics * 2 languages

    # Exact stage transitions on pipeline_jobs
    assert [status for status, _ in job_transitions] == [
        "collecting",
        "filtering",
        "scripting",
        "tts",
        "ready",
    ]
    assert job_transitions[-1] == ("ready", brief_id)

    # DB rows & storage artifacts: 10 main + 10 deep-dive MP3 uploads
    assert len(inserted_topics) == 5
    assert len(inserted_localizations) == 10
    assert len(uploaded_paths) == 20
    for loc in inserted_localizations:
        assert loc["audio_path"].endswith(f"/{loc['language']}.mp3")
        assert loc["deep_dive_script"] is not None
        assert loc["deep_dive_audio_path"].endswith(f"/{loc['language']}_deep_dive.mp3")
        assert loc["deep_dive_duration_sec"] > 0
        assert loc["tts_provenance"]["deep_dive_duration_sec"] == loc["deep_dive_duration_sec"]

    # Provenance completeness
    assert result.provenance is not None
    prov = brief_updates[-1]["run_provenance"]
    assert brief_updates[-1]["status"] == "ready"
    assert prov["node_id"] == "m5"
    assert prov["config_name"] == "local_m5_default"
    assert prov["llm_model"] == "mlx-community/Qwen3.5-27B-MLX-4bit"
    assert prov["prompt_preset_id"] == "v1_concise_tech"
    assert prov["estimated_cost_usd"] == 0.0
    assert set(prov["stage_latencies_ms"]) == {
        "collecting",
        "filtering",
        "scripting",
        "tts",
        "total",
    }
    assert prov["token_counts"]["prompt_tokens"] == 500 + 10 * 200 + 10 * 300
    assert prov["token_counts"]["completion_tokens"] == 200 + 10 * 80 + 10 * 120


@pytest.mark.asyncio
async def test_pipeline_skips_deep_dives_when_disabled_and_records_cloud_cost() -> None:
    """When pregenerate_deep_dives=False (cloud_benchmark), deep-dive fields stay None."""
    articles = _recorded_20_articles()
    settings = _make_settings(node_id="cloud", gemini_key="gem-test-key")
    config = DEFAULT_PIPELINE_PRESETS["cloud_benchmark"]
    brief_id = str(uuid4())
    inserted_localizations: list[dict[str, Any]] = []
    uploaded_paths: list[str] = []

    with respx.mock(assert_all_called=False) as router:
        router.post(f"{SUPABASE_BASE}/rest/v1/briefs").mock(
            return_value=httpx.Response(201, json=[{"id": brief_id}])
        )
        router.patch(f"{SUPABASE_BASE}/rest/v1/briefs").mock(return_value=httpx.Response(204))
        router.post(f"{SUPABASE_BASE}/rest/v1/topics").mock(
            return_value=httpx.Response(
                201,
                json=[{"id": f"t-{i}", "position": i} for i in range(1, 6)],
            )
        )
        router.post(f"{SUPABASE_BASE}/rest/v1/topic_localizations").mock(
            side_effect=_capture_json(inserted_localizations, 201, is_list=True)
        )
        router.post(url__startswith=f"{SUPABASE_BASE}/storage/v1/object/brief-audio/").mock(
            side_effect=_capture_path(uploaded_paths)
        )
        router.post(f"{GEMINI_BASE}/chat/completions").mock(
            side_effect=_make_llm_router_handler(articles)
        )
        router.post(f"{GEMINI_BASE}/audio/speech").mock(
            return_value=httpx.Response(200, content=VALID_MP3_BYTES)
        )

        async with httpx.AsyncClient() as http_client:
            orch = _build_orchestrator(
                settings=settings, config=config, articles=articles, http_client=http_client
            )
            result = await orch.run(job_type="manual_brief", brief_date=BRIEF_DATE)

    assert len(uploaded_paths) == 10  # 5 topics * 2 languages, zero deep-dive MP3s
    assert len(inserted_localizations) == 10
    for loc in inserted_localizations:
        assert loc["deep_dive_script"] is None
        assert loc["deep_dive_audio_path"] is None
        assert loc["deep_dive_duration_sec"] is None
    assert result.provenance is not None
    assert result.provenance.estimated_cost_usd > 0.0


@pytest.mark.asyncio
async def test_pipeline_idempotency_skips_daily_brief_unless_forced_or_manual() -> None:
    articles = _recorded_20_articles()
    settings = _make_settings(node_id="m4")
    config = DEFAULT_PIPELINE_PRESETS["local_m4_fast"]
    existing_id = str(uuid4())
    job_id = str(uuid4())
    job_patches: list[dict[str, Any]] = []

    with respx.mock(assert_all_called=True) as router:
        router.get(f"{SUPABASE_BASE}/rest/v1/briefs").mock(
            return_value=httpx.Response(200, json=[{"id": existing_id}])
        )
        router.patch(f"{SUPABASE_BASE}/rest/v1/pipeline_jobs").mock(
            side_effect=_capture_json(job_patches, 204)
        )

        async with httpx.AsyncClient() as http_client:
            orch = _build_orchestrator(
                settings=settings, config=config, articles=articles, http_client=http_client
            )
            res = await orch.run(job_id=job_id, job_type="daily_brief", brief_date=BRIEF_DATE)

    assert res.skipped is True
    assert res.brief_id == existing_id
    assert len(job_patches) == 1
    assert job_patches[0]["status"] == "ready"
    assert job_patches[0]["brief_id"] == existing_id


@pytest.mark.asyncio
async def test_pipeline_failure_rollback_marks_brief_and_job_failed() -> None:
    articles = _recorded_20_articles()
    settings = _make_settings(node_id="m5")
    config = DEFAULT_PIPELINE_PRESETS["local_m5_default"]
    job_id = str(uuid4())
    brief_id = str(uuid4())
    job_patches: list[dict[str, Any]] = []
    brief_patches: list[dict[str, Any]] = []

    with respx.mock(assert_all_called=False) as router:
        router.patch(f"{SUPABASE_BASE}/rest/v1/pipeline_jobs").mock(
            side_effect=_capture_json(job_patches, 204)
        )
        router.post(f"{SUPABASE_BASE}/rest/v1/briefs").mock(
            return_value=httpx.Response(201, json=[{"id": brief_id}])
        )
        router.patch(f"{SUPABASE_BASE}/rest/v1/briefs").mock(
            side_effect=_capture_json(brief_patches, 204)
        )
        router.post(f"{SUPABASE_BASE}/rest/v1/topics").mock(
            return_value=httpx.Response(
                201, json=[{"id": f"t-{i}", "position": i} for i in range(1, 6)]
            )
        )
        router.post(f"{MLX_BASE}/chat/completions").mock(
            side_effect=_make_llm_router_handler(articles)
        )
        # Fail during TTS stage after brief row exists
        router.post(f"{MLX_BASE}/audio/speech").mock(
            return_value=httpx.Response(500, text="tts exploded")
        )

        async with httpx.AsyncClient() as http_client:
            orch = _build_orchestrator(
                settings=settings, config=config, articles=articles, http_client=http_client
            )
            with pytest.raises(RuntimeError, match="tts exploded"):
                await orch.run(
                    job_id=job_id,
                    job_type="daily_brief",
                    brief_date=BRIEF_DATE,
                    force=True,
                )

    assert brief_patches[-1]["status"] == "failed"
    assert job_patches[-1]["status"] == "failed"
    assert job_patches[-1]["brief_id"] == brief_id
    assert "tts exploded" in job_patches[-1]["error_message"]


@pytest.mark.asyncio
async def test_pipeline_empty_collection_and_repo_validation_errors() -> None:
    with pytest.raises(ValueError, match="http:// or https://"):
        SupabasePipelineRepository(supabase_url="ftp://bad", service_role_key="k")
    with pytest.raises(ValueError, match="service_role_key"):
        SupabasePipelineRepository(supabase_url=SUPABASE_BASE, service_role_key="  ")

    settings = _make_settings(node_id="m4")
    config = DEFAULT_PIPELINE_PRESETS["local_m4_fast"]
    job_patches: list[dict[str, Any]] = []

    with respx.mock(assert_all_called=False) as router:
        router.patch(f"{SUPABASE_BASE}/rest/v1/pipeline_jobs").mock(
            side_effect=_capture_json(job_patches, 204)
        )
        async with httpx.AsyncClient() as http_client:
            orch = _build_orchestrator(
                settings=settings, config=config, articles=[], http_client=http_client
            )
            with pytest.raises(PipelineError, match="0 articles"):
                await orch.run(job_id="job-1", job_type="manual_brief", brief_date=BRIEF_DATE)

    assert [p["status"] for p in job_patches] == ["collecting", "failed"]
    assert "0 articles" in job_patches[-1]["error_message"]

    # Missing TTS client validation
    async with httpx.AsyncClient() as http_client:
        preset = resolve_model_preset(config.llm_preset)
        with pytest.raises(ValueError, match="Missing TTS clients"):
            PipelineOrchestrator(
                settings=settings,
                config=config,
                repository=SupabasePipelineRepository(
                    supabase_url=SUPABASE_BASE, service_role_key="k", client=http_client
                ),
                storage=SupabaseAudioStorage(
                    supabase_url=SUPABASE_BASE, service_role_key="k", client=http_client
                ),
                collector=SourceCollector(include_hackernews=False, rss_feeds=()),
                llm_client=OpenAICompatibleLLMClient.from_preset(
                    settings, preset, client=http_client
                ),
                tts_clients={},
            )


@pytest.mark.asyncio
async def test_live_supabase_pipeline_e2e_persistence() -> None:
    """Live DB + Storage persistence check against local Supabase (ADR-011)."""
    supabase_url = os.environ.get("SUPABASE_URL")
    service_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
    if not supabase_url or not service_key:
        pytest.skip("Set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY for live pipeline E2E.")

    base = supabase_url.rstrip("/")
    svc_headers = {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
        "Prefer": "return=representation",
    }
    articles = _recorded_20_articles()
    settings = WorkerSettings(
        _env_file=None,  # type: ignore[call-arg]
        supabase_url=base,
        supabase_service_role_key=SecretStr(service_key),
        node_id="m4",
        local_mlx_base_url=MLX_BASE,
    )
    # Single-language config with pregenerate_deep_dives=False for fast live DB + Storage check
    base_cfg = DEFAULT_PIPELINE_PRESETS["local_m4_fast"]
    live_cfg = PipelinePresetConfig(
        name=base_cfg.name,
        target_node=base_cfg.target_node,
        llm_preset=base_cfg.llm_preset,
        prompt_preset_id=base_cfg.prompt_preset_id,
        tts_config=base_cfg.tts_config,
        enabled_languages=("en",),
        pregenerate_deep_dives=False,
    )

    async with httpx.AsyncClient(timeout=15.0) as real_client:
        job_resp = await real_client.post(
            f"{base}/rest/v1/pipeline_jobs",
            headers=svc_headers,
            json={
                "job_type": "manual_brief",
                "status": "queued",
                "target_node": "m4",
                "config_snapshot": {"live_e2e_test": True},
            },
        )
        assert job_resp.status_code == 201, job_resp.text
        job_id = str(job_resp.json()[0]["id"])
        created_brief_id: str | None = None
        uploaded_keys: list[str] = []

        try:
            # Mock ONLY LLM & TTS (zero paid calls / no vllm-mlx needed); pass through Supabase!
            with respx.mock(assert_all_called=False) as router:
                router.route(host="127.0.0.1", port=54321).pass_through()
                router.post(f"{MLX_BASE}/chat/completions").mock(
                    side_effect=_make_llm_router_handler(articles)
                )
                router.post(f"{MLX_BASE}/audio/speech").mock(
                    return_value=httpx.Response(200, content=VALID_MP3_BYTES)
                )

                orch = _build_orchestrator(
                    settings=settings,
                    config=live_cfg,
                    articles=articles,
                    http_client=real_client,
                )
                result = await orch.run(
                    job_id=job_id,
                    job_type="manual_brief",
                    brief_date=date(2099, 1, 1),
                )
                created_brief_id = result.brief_id

            assert result.status == "ready"
            assert result.localizations_written == 5

            # Verify persisted rows in real Postgres
            locs_resp = await real_client.get(
                f"{base}/rest/v1/topic_localizations?select=audio_path,duration_sec,topic_id"
                f"&topic_id=in.({','.join(result.topic_ids)})",
                headers=svc_headers,
            )
            assert locs_resp.status_code == 200
            locs = locs_resp.json()
            assert len(locs) == 5
            uploaded_keys = [row["audio_path"] for row in locs]

            # Verify job transitioned to ready with brief_id linked
            job_check = await real_client.get(
                f"{base}/rest/v1/pipeline_jobs?id=eq.{job_id}",
                headers=svc_headers,
            )
            assert job_check.json()[0]["status"] == "ready"
            assert job_check.json()[0]["brief_id"] == created_brief_id
        finally:
            storage = SupabaseAudioStorage(
                supabase_url=base, service_role_key=service_key, client=real_client
            )
            for key in uploaded_keys:
                await storage.delete_object(key)
            await real_client.delete(
                f"{base}/rest/v1/pipeline_jobs?id=eq.{job_id}",
                headers=svc_headers,
            )
            if created_brief_id is not None:
                await real_client.delete(
                    f"{base}/rest/v1/briefs?id=eq.{created_brief_id}",
                    headers=svc_headers,
                )
