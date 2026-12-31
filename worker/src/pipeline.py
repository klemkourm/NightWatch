"""Batch pipeline orchestrator and Supabase persistence layer (Phase 3, Step 3.2).

Coordinates the end-to-end daily/manual brief generation lifecycle:
    collecting -> filtering -> scripting -> tts -> ready

Updates ``pipeline_jobs.status`` and ``heartbeat_at`` at every stage transition
so the mobile Dev Settings screen can monitor progress via Supabase Realtime,
uploads audio strictly via ``AudioStorage`` (ADR-003), persists full
``run_provenance`` / ``tts_provenance`` JSONB records, and rolls back to
``status='failed'`` with ``error_message`` on unhandled errors.
"""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, Literal, Protocol, runtime_checkable

import httpx

from src.agents.deep_diver import run_deep_diver
from src.agents.scriptwriter import run_scriptwriter
from src.agents.signal_filter import run_signal_filter
from src.clients.llm_client import OpenAICompatibleLLMClient
from src.clients.tts_client import OpenAICompatibleTTSClient
from src.collector import SourceCollector
from src.config import (
    LanguageCode,
    PipelinePresetConfig,
    WorkerSettings,
    resolve_model_preset,
)
from src.prompts.registry import resolve_prompt_preset
from src.schemas import (
    DeepDiveOutput,
    OralScriptOutput,
    RunProvenance,
    SelectedTopic,
    TokenUsage,
    TTSProvenance,
)
from src.storage import AudioStorage

JobType = Literal["daily_brief", "manual_brief", "on_demand_deep_dive"]
JobStatus = Literal["queued", "collecting", "filtering", "scripting", "tts", "ready", "failed"]
BriefStatus = Literal["generating", "ready", "failed"]


class PipelineError(RuntimeError):
    """Raised when a pipeline stage or Supabase persistence call fails."""


@dataclass(frozen=True)
class TopicLocalizationRecord:
    """Row payload written to ``public.topic_localizations``."""

    topic_id: str
    language: LanguageCode
    title: str
    script_text: str
    audio_path: str
    duration_sec: float
    deep_dive_script: str | None
    deep_dive_audio_path: str | None
    deep_dive_duration_sec: float | None
    tts_provenance: dict[str, Any]

    def to_db_row(self) -> dict[str, Any]:
        return {
            "topic_id": self.topic_id,
            "language": self.language,
            "title": self.title,
            "script_text": self.script_text,
            "audio_path": self.audio_path,
            "duration_sec": self.duration_sec,
            "deep_dive_script": self.deep_dive_script,
            "deep_dive_audio_path": self.deep_dive_audio_path,
            "deep_dive_duration_sec": self.deep_dive_duration_sec,
            "tts_provenance": self.tts_provenance,
        }


@dataclass(frozen=True)
class PipelineRunResult:
    """Summary returned after a pipeline execution (or idempotent skip)."""

    brief_id: str
    brief_date: date
    status: BriefStatus
    skipped: bool = False
    topic_ids: tuple[str, ...] = ()
    localizations_written: int = 0
    provenance: RunProvenance | None = None
    source_errors: dict[str, str] = field(default_factory=dict)


@runtime_checkable
class PipelineRepository(Protocol):
    """Database persistence contract for pipeline jobs, briefs, and topics."""

    async def update_job_status(
        self,
        job_id: str,
        status: JobStatus,
        *,
        brief_id: str | None = None,
        error_message: str | None = None,
    ) -> None: ...

    async def find_ready_brief_for_date(
        self,
        brief_date: date,
        *,
        theme: str = "ai",
    ) -> str | None: ...

    async def create_brief(
        self,
        *,
        brief_date: date,
        theme: str,
        run_provenance: dict[str, Any],
    ) -> str: ...

    async def update_brief(
        self,
        brief_id: str,
        *,
        status: BriefStatus,
        run_provenance: dict[str, Any],
    ) -> None: ...

    async def insert_topics(
        self,
        brief_id: str,
        topics: Sequence[SelectedTopic],
    ) -> list[str]: ...

    async def insert_topic_localizations(
        self,
        records: Sequence[TopicLocalizationRecord],
    ) -> None: ...


class SupabasePipelineRepository:
    """PostgREST implementation of ``PipelineRepository`` using ``service_role``."""

    def __init__(
        self,
        *,
        supabase_url: str,
        service_role_key: str,
        timeout_sec: float = 30.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url = supabase_url.strip().rstrip("/")
        if not self._base_url.startswith(("http://", "https://")):
            raise ValueError(
                f"supabase_url must start with http:// or https://, got {supabase_url!r}"
            )
        if not service_role_key.strip():
            raise ValueError("service_role_key must not be empty")
        self._service_role_key = service_role_key.strip()
        self._timeout_sec = timeout_sec
        self._external_client = client

    def _headers(self, extra: Mapping[str, str] | None = None) -> dict[str, str]:
        headers = {
            "apikey": self._service_role_key,
            "Authorization": f"Bearer {self._service_role_key}",
            "Content-Type": "application/json",
        }
        if extra:
            headers.update(extra)
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str] | None = None,
        json_body: Any = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        url = f"{self._base_url}{path}"
        headers = self._headers(extra_headers)
        if self._external_client is not None:
            return await self._external_client.request(
                method, url, params=params, headers=headers, json=json_body
            )
        async with httpx.AsyncClient(timeout=self._timeout_sec) as client:
            return await client.request(method, url, params=params, headers=headers, json=json_body)

    async def update_job_status(
        self,
        job_id: str,
        status: JobStatus,
        *,
        brief_id: str | None = None,
        error_message: str | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "status": status,
            "heartbeat_at": datetime.now(UTC).isoformat(),
        }
        if brief_id is not None:
            payload["brief_id"] = brief_id
        if error_message is not None:
            payload["error_message"] = error_message[:1000]
        elif status != "failed":
            payload["error_message"] = None

        resp = await self._request(
            "PATCH",
            "/rest/v1/pipeline_jobs",
            params={"id": f"eq.{job_id}"},
            json_body=payload,
        )
        if resp.status_code not in {200, 204}:
            raise PipelineError(
                f"Failed to update pipeline_jobs {job_id!r} to {status!r} "
                f"(HTTP {resp.status_code}): {resp.text[:300]}"
            )

    async def find_ready_brief_for_date(
        self,
        brief_date: date,
        *,
        theme: str = "ai",
    ) -> str | None:
        resp = await self._request(
            "GET",
            "/rest/v1/briefs",
            params={
                "select": "id",
                "brief_date": f"eq.{brief_date.isoformat()}",
                "theme": f"eq.{theme}",
                "status": "eq.ready",
                "order": "created_at.desc",
                "limit": "1",
            },
        )
        if resp.status_code != 200:
            raise PipelineError(
                f"Failed to query existing briefs (HTTP {resp.status_code}): {resp.text[:300]}"
            )
        rows = resp.json()
        if isinstance(rows, list) and rows and isinstance(rows[0].get("id"), str):
            return str(rows[0]["id"])
        return None

    async def create_brief(
        self,
        *,
        brief_date: date,
        theme: str,
        run_provenance: dict[str, Any],
    ) -> str:
        resp = await self._request(
            "POST",
            "/rest/v1/briefs",
            json_body={
                "brief_date": brief_date.isoformat(),
                "theme": theme,
                "status": "generating",
                "run_provenance": run_provenance,
            },
            extra_headers={"Prefer": "return=representation"},
        )
        if resp.status_code not in {200, 201}:
            raise PipelineError(
                f"Failed to insert brief (HTTP {resp.status_code}): {resp.text[:300]}"
            )
        rows = resp.json()
        if not isinstance(rows, list) or not rows or not isinstance(rows[0].get("id"), str):
            raise PipelineError(f"Unexpected brief insert response: {rows!r}")
        return str(rows[0]["id"])

    async def update_brief(
        self,
        brief_id: str,
        *,
        status: BriefStatus,
        run_provenance: dict[str, Any],
    ) -> None:
        resp = await self._request(
            "PATCH",
            "/rest/v1/briefs",
            params={"id": f"eq.{brief_id}"},
            json_body={
                "status": status,
                "run_provenance": run_provenance,
            },
        )
        if resp.status_code not in {200, 204}:
            raise PipelineError(
                f"Failed to update brief {brief_id!r} (HTTP {resp.status_code}): {resp.text[:300]}"
            )

    async def insert_topics(
        self,
        brief_id: str,
        topics: Sequence[SelectedTopic],
    ) -> list[str]:
        rows_payload = [
            {
                "brief_id": brief_id,
                "position": topic.position,
                "sub_theme": topic.sub_theme,
                "impact_score": topic.impact_score,
                "source_url": topic.source_url,
                "source_name": topic.source_name,
                "raw_excerpt": topic.raw_excerpt,
                "key_facts": topic.key_facts,
            }
            for topic in topics
        ]
        resp = await self._request(
            "POST",
            "/rest/v1/topics",
            json_body=rows_payload,
            extra_headers={"Prefer": "return=representation"},
        )
        if resp.status_code not in {200, 201}:
            raise PipelineError(
                f"Failed to insert topics (HTTP {resp.status_code}): {resp.text[:300]}"
            )
        rows = resp.json()
        if not isinstance(rows, list) or len(rows) != len(topics):
            raise PipelineError(f"Unexpected topics insert response: {rows!r}")
        sorted_rows = sorted(rows, key=lambda row: int(row["position"]))
        return [str(row["id"]) for row in sorted_rows]

    async def insert_topic_localizations(
        self,
        records: Sequence[TopicLocalizationRecord],
    ) -> None:
        if not records:
            return
        resp = await self._request(
            "POST",
            "/rest/v1/topic_localizations",
            json_body=[rec.to_db_row() for rec in records],
            extra_headers={"Prefer": "return=minimal"},
        )
        if resp.status_code not in {200, 201, 204}:
            raise PipelineError(
                f"Failed to insert topic_localizations (HTTP {resp.status_code}): {resp.text[:300]}"
            )


class PipelineOrchestrator:
    """Executes collecting -> filtering -> scripting -> tts -> ready."""

    def __init__(
        self,
        *,
        settings: WorkerSettings,
        config: PipelinePresetConfig,
        repository: PipelineRepository,
        storage: AudioStorage,
        collector: SourceCollector,
        llm_client: OpenAICompatibleLLMClient,
        tts_clients: Mapping[LanguageCode, OpenAICompatibleTTSClient],
    ) -> None:
        missing_tts = [lang for lang in config.enabled_languages if lang not in tts_clients]
        if missing_tts:
            raise ValueError(f"Missing TTS clients for enabled languages: {missing_tts}")
        self._settings = settings
        self._config = config
        self._repo = repository
        self._storage = storage
        self._collector = collector
        self._llm = llm_client
        self._tts = dict(tts_clients)

    def _build_tts_engines_map(self) -> dict[LanguageCode, str]:
        return {
            lang: (
                f"{self._config.tts_config[lang].provider}:"
                f"{self._config.tts_config[lang].model}:"
                f"{self._config.tts_config[lang].voice}"
            )
            for lang in self._config.enabled_languages
        }

    async def _transition_job(
        self,
        job_id: str | None,
        status: JobStatus,
        *,
        brief_id: str | None = None,
        error_message: str | None = None,
    ) -> None:
        if job_id is not None:
            await self._repo.update_job_status(
                job_id,
                status,
                brief_id=brief_id,
                error_message=error_message,
            )

    async def run(
        self,
        *,
        job_id: str | None = None,
        job_type: JobType = "daily_brief",
        brief_date: date | None = None,
        theme: str = "ai",
        force: bool = False,
    ) -> PipelineRunResult:
        """Execute a full brief generation run with stage tracking and rollback."""
        target_date = brief_date or datetime.now(UTC).date()
        started_at = datetime.now(UTC)
        total_start = time.perf_counter()
        stage_latencies_ms: dict[str, int] = {}
        prompt_tokens = 0
        completion_tokens = 0
        brief_id: str | None = None

        model_preset = resolve_model_preset(self._config.llm_preset)
        prompt_preset = resolve_prompt_preset(self._config.prompt_preset_id)
        tts_engines = self._build_tts_engines_map()

        def _make_provenance(completed_at: datetime | None = None) -> RunProvenance:
            usage = TokenUsage(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens)
            return RunProvenance(
                node_id=self._settings.node_id,
                config_name=self._config.name,
                llm_model=self._config.llm_preset,
                prompt_preset_id=self._config.prompt_preset_id,
                tts_engines=tts_engines,
                stage_latencies_ms=dict(stage_latencies_ms),
                token_counts=usage,
                estimated_cost_usd=model_preset.estimate_cost_usd(prompt_tokens, completion_tokens),
                started_at=started_at,
                completed_at=completed_at,
            )

        try:
            # Idempotency: skip scheduled daily_brief if today's brief is already ready
            if job_type == "daily_brief" and not force:
                existing_brief_id = await self._repo.find_ready_brief_for_date(
                    target_date, theme=theme
                )
                if existing_brief_id is not None:
                    await self._transition_job(job_id, "ready", brief_id=existing_brief_id)
                    return PipelineRunResult(
                        brief_id=existing_brief_id,
                        brief_date=target_date,
                        status="ready",
                        skipped=True,
                    )

            # Stage 1: collecting
            await self._transition_job(job_id, "collecting")
            t0 = time.perf_counter()
            collection = await self._collector.collect()
            stage_latencies_ms["collecting"] = int(round((time.perf_counter() - t0) * 1000))
            if not collection.articles:
                raise PipelineError("Collection stage returned 0 articles from all sources")
            full_text_by_url = {
                article.source_url: article.full_text for article in collection.articles
            }

            # Stage 2: filtering
            await self._transition_job(job_id, "filtering")
            t0 = time.perf_counter()
            filter_res = await run_signal_filter(
                collection.articles,
                llm_client=self._llm,
                prompt_preset=prompt_preset,
            )
            stage_latencies_ms["filtering"] = int(round((time.perf_counter() - t0) * 1000))
            prompt_tokens += filter_res.token_usage.prompt_tokens
            completion_tokens += filter_res.token_usage.completion_tokens
            selected_topics = sorted(filter_res.data.topics, key=lambda topic: topic.position)

            # Stage 3: scripting (+ conditional deep-dive script generation)
            await self._transition_job(job_id, "scripting")
            t0 = time.perf_counter()
            scripts: dict[tuple[int, LanguageCode], OralScriptOutput] = {}
            deep_dives: dict[tuple[int, LanguageCode], DeepDiveOutput] = {}
            total_topics = len(selected_topics)
            for lang in self._config.enabled_languages:
                prev_title: str | None = None
                for topic in selected_topics:
                    script_res = await run_scriptwriter(
                        topic,
                        language=lang,
                        total_topics=total_topics,
                        llm_client=self._llm,
                        prompt_preset=prompt_preset,
                        previous_topic_title=prev_title,
                        brief_date=target_date.isoformat(),
                    )
                    prompt_tokens += script_res.token_usage.prompt_tokens
                    completion_tokens += script_res.token_usage.completion_tokens
                    scripts[(topic.position, lang)] = script_res.data
                    prev_title = script_res.data.title

                    if self._config.pregenerate_deep_dives:
                        dd_res = await run_deep_diver(
                            topic,
                            language=lang,
                            script_text=script_res.data.script_text,
                            llm_client=self._llm,
                            prompt_preset=prompt_preset,
                            full_text=full_text_by_url.get(topic.source_url),
                        )
                        prompt_tokens += dd_res.token_usage.prompt_tokens
                        completion_tokens += dd_res.token_usage.completion_tokens
                        deep_dives[(topic.position, lang)] = dd_res.data
            stage_latencies_ms["scripting"] = int(round((time.perf_counter() - t0) * 1000))

            # Stage 4: tts + storage upload + DB persistence
            await self._transition_job(job_id, "tts")
            t0 = time.perf_counter()
            brief_id = await self._repo.create_brief(
                brief_date=target_date,
                theme=theme,
                run_provenance=_make_provenance().model_dump(mode="json"),
            )
            topic_ids = await self._repo.insert_topics(brief_id, selected_topics)
            date_prefix = target_date.isoformat()

            localization_records: list[TopicLocalizationRecord] = []
            for topic, topic_id in zip(selected_topics, topic_ids, strict=True):
                for lang in self._config.enabled_languages:
                    oral = scripts[(topic.position, lang)]
                    tts_res = await self._tts[lang].synthesize(oral.script_text)
                    audio_path = f"{date_prefix}/{brief_id}/{topic_id}/{lang}.mp3"
                    stored_audio_path = await self._storage.upload_mp3(
                        audio_path, tts_res.audio_bytes
                    )

                    dd_script: str | None = None
                    dd_audio_path: str | None = None
                    dd_duration_sec: float | None = None
                    dd_chunks = 0
                    if self._config.pregenerate_deep_dives:
                        dd_output = deep_dives[(topic.position, lang)]
                        dd_script = dd_output.deep_dive_script
                        dd_tts_res = await self._tts[lang].synthesize(dd_script)
                        dd_raw_path = f"{date_prefix}/{brief_id}/{topic_id}/{lang}_deep_dive.mp3"
                        dd_audio_path = await self._storage.upload_mp3(
                            dd_raw_path, dd_tts_res.audio_bytes
                        )
                        dd_duration_sec = dd_tts_res.duration_sec
                        dd_chunks = dd_tts_res.chunks

                    tts_prov = TTSProvenance(
                        language=lang,
                        provider=tts_res.provider,
                        model=tts_res.model,
                        voice=tts_res.voice,
                        duration_sec=tts_res.duration_sec,
                        deep_dive_duration_sec=dd_duration_sec,
                        chunks=tts_res.chunks + dd_chunks,
                    )
                    localization_records.append(
                        TopicLocalizationRecord(
                            topic_id=topic_id,
                            language=lang,
                            title=oral.title,
                            script_text=oral.script_text,
                            audio_path=stored_audio_path,
                            duration_sec=tts_res.duration_sec,
                            deep_dive_script=dd_script,
                            deep_dive_audio_path=dd_audio_path,
                            deep_dive_duration_sec=dd_duration_sec,
                            tts_provenance=tts_prov.model_dump(mode="json"),
                        )
                    )

            await self._repo.insert_topic_localizations(localization_records)
            stage_latencies_ms["tts"] = int(round((time.perf_counter() - t0) * 1000))

            # Stage 5: ready
            stage_latencies_ms["total"] = int(round((time.perf_counter() - total_start) * 1000))
            final_provenance = _make_provenance(completed_at=datetime.now(UTC))
            await self._repo.update_brief(
                brief_id,
                status="ready",
                run_provenance=final_provenance.model_dump(mode="json"),
            )
            await self._transition_job(job_id, "ready", brief_id=brief_id)

            return PipelineRunResult(
                brief_id=brief_id,
                brief_date=target_date,
                status="ready",
                skipped=False,
                topic_ids=tuple(topic_ids),
                localizations_written=len(localization_records),
                provenance=final_provenance,
                source_errors=dict(collection.source_errors),
            )
        except Exception as exc:
            stage_latencies_ms["total"] = int(round((time.perf_counter() - total_start) * 1000))
            if brief_id is not None:
                await self._repo.update_brief(
                    brief_id,
                    status="failed",
                    run_provenance=_make_provenance(completed_at=datetime.now(UTC)).model_dump(
                        mode="json"
                    ),
                )
            await self._transition_job(
                job_id,
                "failed",
                brief_id=brief_id,
                error_message=str(exc),
            )
            raise
