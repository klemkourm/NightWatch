"""Pydantic v2 domain & agent I/O schemas for the NightWatch worker (Phase 2, Step 2.1.3).

Defines strictly validated data contracts for raw collected articles, Agent 1
signal selection, Agent 2 oral scripts, Agent 3 technical deep dives, and
``briefs.run_provenance`` / ``topic_localizations.tts_provenance`` JSONB records.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.config import LanguageCode, NodeId, ProviderName

FeedCategory = Literal["hn", "lab_rss", "arxiv", "blog", "other"]

_MARKDOWN_HEADING_RE = re.compile(r"(?m)^\s*#{1,6}\s+")
_MARKDOWN_BULLET_RE = re.compile(r"(?m)^\s*(?:[-*•]|\d+\.)\s+")
_URL_RE = re.compile(r"https?://", re.IGNORECASE)


def _validate_http_url(value: str) -> str:
    cleaned = value.strip()
    if not cleaned.startswith(("http://", "https://")):
        raise ValueError(f"URL must start with http:// or https://, got {value!r}")
    return cleaned


def _validate_oral_script(value: str) -> str:
    """Enforce oral-readiness invariants from Block C: no markdown, bullets, or URLs."""
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Oral script must not be empty")
    if "**" in cleaned or "__" in cleaned or "`" in cleaned:
        raise ValueError("Oral script must not contain markdown formatting (**, __, or `)")
    if _MARKDOWN_HEADING_RE.search(cleaned):
        raise ValueError("Oral script must not contain markdown headings")
    if _MARKDOWN_BULLET_RE.search(cleaned):
        raise ValueError("Oral script must not contain bullet or numbered lists")
    if _URL_RE.search(cleaned):
        raise ValueError("Oral script must not contain raw URLs")
    return cleaned


class RawArticle(BaseModel):
    """Normalized article produced by worker/src/collector.py."""

    model_config = ConfigDict(extra="forbid")

    source_name: str = Field(min_length=1)
    source_url: str = Field(min_length=1)
    title: str = Field(min_length=1)
    published_at: datetime
    raw_excerpt: str = Field(min_length=1)
    full_text: str | None = None
    feed_category: FeedCategory = "other"

    @field_validator("source_url")
    @classmethod
    def _check_url(cls, value: str) -> str:
        return _validate_http_url(value)

    @field_validator("source_name", "title", "raw_excerpt")
    @classmethod
    def _check_non_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be blank")
        return cleaned


class SelectedTopic(BaseModel):
    """Single ranked, deduplicated topic chosen by Agent 1 (Signal Filter)."""

    model_config = ConfigDict(extra="forbid")

    position: int = Field(ge=1)
    working_title: str = Field(min_length=1)
    sub_theme: str = Field(min_length=1)
    impact_score: int = Field(ge=1, le=10)
    source_url: str = Field(min_length=1)
    source_name: str = Field(min_length=1)
    raw_excerpt: str = Field(min_length=1)
    key_facts: list[str] = Field(min_length=1)

    @field_validator("source_url")
    @classmethod
    def _check_url(cls, value: str) -> str:
        return _validate_http_url(value)

    @field_validator("key_facts")
    @classmethod
    def _check_key_facts(cls, facts: list[str]) -> list[str]:
        cleaned = [fact.strip() for fact in facts if fact.strip()]
        if not cleaned:
            raise ValueError("key_facts must contain at least one non-empty fact")
        return cleaned


class SignalSelectionOutput(BaseModel):
    """Structured JSON output of Agent 1 (Top 1–6 deduplicated topics)."""

    model_config = ConfigDict(extra="forbid")

    topics: list[SelectedTopic] = Field(min_length=1, max_length=6)

    @model_validator(mode="after")
    def _validate_unique_positions_and_urls(self) -> SignalSelectionOutput:
        positions = [topic.position for topic in self.topics]
        expected_positions = list(range(1, len(self.topics) + 1))
        if sorted(positions) != expected_positions:
            raise ValueError(
                f"Topic positions must be contiguous 1..{len(self.topics)}, got {positions}"
            )
        urls = [topic.source_url for topic in self.topics]
        if len(set(urls)) != len(urls):
            raise ValueError("Selected topics must have unique source_url values")
        return self


class OralScriptOutput(BaseModel):
    """Structured JSON output of Agent 2 (Multilingual oral brief script)."""

    model_config = ConfigDict(extra="forbid")

    language: LanguageCode
    title: str = Field(min_length=1, max_length=140)
    script_text: str = Field(min_length=1)

    @field_validator("title")
    @classmethod
    def _check_title(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title must not be blank")
        return cleaned

    @field_validator("script_text")
    @classmethod
    def _check_script_text(cls, value: str) -> str:
        return _validate_oral_script(value)

    @property
    def word_count(self) -> int:
        return len(self.script_text.split())


class DeepDiveOutput(BaseModel):
    """Structured JSON output of Agent 3 (Multilingual technical deep-dive script)."""

    model_config = ConfigDict(extra="forbid")

    language: LanguageCode
    deep_dive_script: str = Field(min_length=1)

    @field_validator("deep_dive_script")
    @classmethod
    def _check_deep_dive_script(cls, value: str) -> str:
        return _validate_oral_script(value)

    @property
    def word_count(self) -> int:
        return len(self.deep_dive_script.split())


class TokenUsage(BaseModel):
    """Aggregate prompt/completion token counts for a pipeline run."""

    model_config = ConfigDict(extra="forbid")

    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class TTSProvenance(BaseModel):
    """Per-localization TTS metadata stored in ``topic_localizations.tts_provenance``."""

    model_config = ConfigDict(extra="forbid")

    language: LanguageCode
    provider: ProviderName
    model: str = Field(min_length=1)
    voice: str = Field(min_length=1)
    duration_sec: float = Field(ge=0.0)
    deep_dive_duration_sec: float | None = Field(default=None, ge=0.0)
    chunks: int = Field(default=1, ge=1)


class RunProvenance(BaseModel):
    """End-to-end R&D run metadata persisted in ``briefs.run_provenance``."""

    model_config = ConfigDict(extra="forbid")

    node_id: NodeId
    config_name: str = Field(min_length=1)
    llm_model: str = Field(min_length=1)
    prompt_preset_id: str = Field(min_length=1)
    tts_engines: dict[LanguageCode, str] = Field(min_length=1)
    stage_latencies_ms: dict[str, int] = Field(default_factory=dict)
    token_counts: TokenUsage = Field(default_factory=TokenUsage)
    estimated_cost_usd: float = Field(default=0.0, ge=0.0)
    started_at: datetime
    completed_at: datetime | None = None

    @field_validator("stage_latencies_ms")
    @classmethod
    def _check_non_negative_latencies(cls, latencies: dict[str, int]) -> dict[str, int]:
        for stage, ms in latencies.items():
            if ms < 0:
                raise ValueError(f"Latency for stage {stage!r} must be >= 0, got {ms}")
        return latencies

    @model_validator(mode="after")
    def _check_time_order(self) -> RunProvenance:
        if self.completed_at is not None and self.completed_at < self.started_at:
            raise ValueError("completed_at must not be earlier than started_at")
        return self
