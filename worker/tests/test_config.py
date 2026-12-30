"""Unit tests for worker/src/config.py (Phase 2, Step 2.1.1)."""

from __future__ import annotations

import pytest
from pydantic import SecretStr, ValidationError
from src.config import (
    DEFAULT_PIPELINE_PRESETS,
    MODEL_PRESET_REGISTRY,
    ModelPreset,
    WorkerSettings,
    resolve_model_preset,
)


def _make_settings(**overrides: object) -> WorkerSettings:
    defaults: dict[str, object] = {
        "supabase_url": "http://127.0.0.1:54321/",
        "supabase_service_role_key": SecretStr("service-role-secret"),
        "node_id": "m5",
    }
    defaults.update(overrides)
    return WorkerSettings(_env_file=None, **defaults)  # type: ignore[call-arg, arg-type]


def test_worker_settings_normalizes_urls_and_capabilities() -> None:
    m5 = _make_settings(node_id="m5", local_mlx_base_url="http://127.0.0.1:8000/v1/")
    assert m5.supabase_url == "http://127.0.0.1:54321"
    assert m5.local_mlx_base_url == "http://127.0.0.1:8000/v1"
    assert m5.supabase_audio_bucket == "brief-audio"
    assert m5.node_capabilities == ["any_local", "m5"]

    m4 = _make_settings(node_id="m4")
    assert m4.node_capabilities == ["any_local", "m4"]

    cloud = _make_settings(node_id="cloud")
    assert cloud.node_capabilities == ["cloud"]


def test_worker_settings_rejects_invalid_url_and_empty_secret() -> None:
    with pytest.raises(ValidationError, match="http:// or https://"):
        _make_settings(supabase_url="ftp://invalid.local")

    with pytest.raises(ValidationError, match="SUPABASE_SERVICE_ROLE_KEY"):
        _make_settings(supabase_service_role_key=SecretStr("   "))


def test_model_preset_registry_and_cost_estimation() -> None:
    qwen_27b = resolve_model_preset("mlx-community/Qwen3.5-27B-MLX-4bit")
    assert qwen_27b.provider == "vllm_mlx"
    assert qwen_27b.is_thinking_model is True
    assert qwen_27b.estimate_cost_usd(50_000, 10_000) == 0.0

    flash = resolve_model_preset("gemini-3.8-flash")
    assert flash.provider == "gemini"
    assert flash.estimate_cost_usd(1_000_000, 1_000_000) == pytest.approx(0.75)

    with pytest.raises(ValueError, match="non-negative"):
        flash.estimate_cost_usd(-1, 10)

    with pytest.raises(KeyError, match="Unknown LLM preset"):
        resolve_model_preset("nonexistent-model")


def test_default_pipeline_presets_match_registered_models() -> None:
    assert set(DEFAULT_PIPELINE_PRESETS) == {
        "local_m5_default",
        "local_m4_fast",
        "cloud_benchmark",
    }
    for preset in DEFAULT_PIPELINE_PRESETS.values():
        assert preset.llm_preset in MODEL_PRESET_REGISTRY
        assert set(preset.tts_config) == {"en", "fr"}


def test_resolve_llm_endpoint_local_and_cloud_providers() -> None:
    settings = _make_settings(
        gemini_api_key=SecretStr("gem-key"),
        openai_api_key=SecretStr("oai-key"),
    )
    local_preset = resolve_model_preset("mlx-community/Qwen3.5-9B-MLX-4bit")
    assert settings.resolve_llm_endpoint(local_preset) == (
        "http://127.0.0.1:8000/v1",
        "not-needed",
    )

    gemini_preset = resolve_model_preset("gemini-3.8-flash")
    assert settings.resolve_llm_endpoint(gemini_preset) == (
        "https://generativelanguage.googleapis.com/v1beta/openai",
        "gem-key",
    )

    openai_preset = ModelPreset(
        preset_id="gpt-test",
        provider="openai",
        model_id="gpt-test",
        base_url_kind="openai",
        max_context_tokens=128_000,
    )
    assert settings.resolve_llm_endpoint(openai_preset) == (
        "https://api.openai.com/v1",
        "oai-key",
    )

    no_keys = _make_settings()
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        no_keys.resolve_llm_endpoint(gemini_preset)
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        no_keys.resolve_llm_endpoint(openai_preset)
