"""Unit tests for worker/src/schemas.py (Phase 2, Step 2.1.3)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from src.schemas import (
    DeepDiveOutput,
    OralScriptOutput,
    RawArticle,
    RunProvenance,
    SelectedTopic,
    SignalSelectionOutput,
    TokenUsage,
    TTSProvenance,
)


def _topic(position: int, url: str = "https://example.com/post") -> SelectedTopic:
    return SelectedTopic(
        position=position,
        working_title=f"Topic {position}",
        sub_theme="inference",
        impact_score=8,
        source_url=url,
        source_name="HackerNews",
        raw_excerpt="Concise technical summary of the release.",
        key_facts=["Fact one", "Fact two"],
    )


def test_raw_article_validation() -> None:
    now = datetime.now(UTC)
    article = RawArticle(
        source_name="  Anthropic Blog ",
        source_url="https://anthropic.com/news/model",
        title="New Model Release",
        published_at=now,
        raw_excerpt="Summary text.",
        feed_category="lab_rss",
    )
    assert article.source_name == "Anthropic Blog"

    with pytest.raises(ValidationError, match="http:// or https://"):
        RawArticle(
            source_name="HN",
            source_url="not-a-url",
            title="Bad",
            published_at=now,
            raw_excerpt="Text",
        )

    with pytest.raises(ValidationError, match="blank"):
        RawArticle(
            source_name="   ",
            source_url="https://example.com/a",
            title="Title",
            published_at=now,
            raw_excerpt="Text",
        )


def test_signal_selection_output_enforces_positions_and_dedup() -> None:
    selection = SignalSelectionOutput(
        topics=[
            _topic(1, "https://example.com/1"),
            _topic(2, "https://example.com/2"),
        ]
    )
    assert len(selection.topics) == 2

    with pytest.raises(ValidationError, match="contiguous"):
        SignalSelectionOutput(
            topics=[
                _topic(1, "https://example.com/1"),
                _topic(3, "https://example.com/3"),
            ]
        )

    with pytest.raises(ValidationError, match="unique source_url"):
        SignalSelectionOutput(
            topics=[
                _topic(1, "https://example.com/same"),
                _topic(2, "https://example.com/same"),
            ]
        )

    with pytest.raises(ValidationError, match="at least one non-empty fact"):
        SelectedTopic(
            position=1,
            working_title="Empty Facts",
            sub_theme="models",
            impact_score=7,
            source_url="https://example.com/empty",
            source_name="ArXiv",
            raw_excerpt="Abstract",
            key_facts=["   "],
        )


def test_oral_and_deep_dive_scripts_reject_markdown_and_urls() -> None:
    oral = OralScriptOutput(
        language="en",
        title="Fast Local Inference",
        script_text="Local four-bit quantization cut latency in half on Apple Silicon.",
    )
    assert oral.word_count == 10

    deep = DeepDiveOutput(
        language="fr",
        deep_dive_script="L'architecture utilise une quantification par bloc sur quatre bits.",
    )
    assert deep.word_count == 9

    bad_scripts = [
        "   ",
        "Check **bold text** here.",
        "# Heading\nSome body text.",
        "Points:\n- First bullet",
        "Read more at https://example.com/article.",
    ]
    for bad in bad_scripts:
        with pytest.raises(ValidationError):
            OralScriptOutput(language="en", title="Test", script_text=bad)
        with pytest.raises(ValidationError):
            DeepDiveOutput(language="en", deep_dive_script=bad)

    with pytest.raises(ValidationError, match="blank"):
        OralScriptOutput(language="en", title="   ", script_text="Valid spoken text.")


def test_provenance_models_and_constraints() -> None:
    started = datetime.now(UTC)
    completed = started + timedelta(seconds=42)

    usage = TokenUsage(prompt_tokens=1200, completion_tokens=450)
    assert usage.total_tokens == 1650

    tts_prov = TTSProvenance(
        language="en",
        provider="vllm_mlx",
        model="kokoro",
        voice="af_heart",
        duration_sec=54.2,
        deep_dive_duration_sec=128.5,
        chunks=2,
    )
    assert tts_prov.chunks == 2

    prov = RunProvenance(
        node_id="m5",
        config_name="local_m5_default",
        llm_model="mlx-community/Qwen3.5-27B-MLX-4bit",
        prompt_preset_id="v1_concise_tech",
        tts_engines={"en": "vllm_mlx:kokoro:af_heart", "fr": "vllm_mlx:chatterbox:default"},
        stage_latencies_ms={"collecting": 3200, "filtering": 4100, "scripting": 8900, "tts": 15400},
        token_counts=usage,
        estimated_cost_usd=0.0,
        started_at=started,
        completed_at=completed,
    )
    dumped = prov.model_dump(mode="json")
    assert dumped["node_id"] == "m5"
    assert dumped["estimated_cost_usd"] == 0.0

    with pytest.raises(ValidationError, match="must be >= 0"):
        RunProvenance(
            node_id="m4",
            config_name="local_m4_fast",
            llm_model="mlx-community/Qwen3.5-9B-MLX-4bit",
            prompt_preset_id="v1_concise_tech",
            tts_engines={"en": "vllm_mlx:kokoro:af_heart"},
            stage_latencies_ms={"tts": -5},
            started_at=started,
        )

    with pytest.raises(ValidationError, match="completed_at"):
        RunProvenance(
            node_id="cloud",
            config_name="cloud_benchmark",
            llm_model="gemini-3.8-flash",
            prompt_preset_id="v1_concise_tech",
            tts_engines={"en": "gemini:gemini-3.8-flash-tts:Kore"},
            started_at=completed,
            completed_at=started,
        )
