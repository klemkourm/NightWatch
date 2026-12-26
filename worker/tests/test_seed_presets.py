"""Phase 1 Step 1.2.1: Validate supabase/seed.sql R&D pipeline presets.

Parses the seeded ``VALUES`` tuples from ``supabase/seed.sql`` and asserts:
- Idempotent ``ON CONFLICT (name) DO UPDATE`` upsert targeting ``public.pipeline_configs``.
- Exact three V1 presets (``local_m5_default``, ``local_m4_fast``, ``cloud_benchmark``).
- Exactly one active default preset (``local_m5_default``).
- Valid JSONB ``tts_config_json`` payloads with ``en`` and ``fr`` provider/model/voice keys.
- Full compliance with ``001_initial_schema.sql`` CHECK constraints.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
SEED_SQL_PATH = REPO_ROOT / "supabase" / "seed.sql"

ALLOWED_TARGET_NODES = {"any_local", "m5", "m4", "cloud"}
ALLOWED_LANGUAGES = {"en", "fr"}
ALLOWED_LIVE_MODELS = {"gemini-4-live", "gemini-3.8-live"}

TUPLE_PATTERN = re.compile(
    r"\(\s*"
    r"'(?P<name>[^']+)'\s*,\s*"
    r"(?P<is_active>true|false)\s*,\s*"
    r"'(?P<target_node>[^']+)'\s*,\s*"
    r"'(?P<llm_preset>[^']+)'\s*,\s*"
    r"'(?P<prompt_preset_id>[^']+)'\s*,\s*"
    r"'(?P<tts_json>\{.*?\})'::jsonb\s*,\s*"
    r"ARRAY\[(?P<enabled_languages>[^\]]+)\]::text\[\]\s*,\s*"
    r"(?P<pregenerate_deep_dives>true|false)\s*,\s*"
    r"'(?P<live_model>[^']+)'\s*,\s*"
    r"(?P<live_google_search_enabled>true|false)\s*"
    r"\)",
    re.DOTALL,
)


def _parse_seed_presets(sql: str) -> dict[str, dict[str, Any]]:
    presets: dict[str, dict[str, Any]] = {}
    for match in TUPLE_PATTERN.finditer(sql):
        name = match.group("name")
        assert name not in presets, f"Duplicate preset in seed.sql: {name}"
        langs = re.findall(r"'([^']+)'", match.group("enabled_languages"))
        presets[name] = {
            "is_active": match.group("is_active") == "true",
            "target_node": match.group("target_node"),
            "llm_preset": match.group("llm_preset"),
            "prompt_preset_id": match.group("prompt_preset_id"),
            "tts_config_json": json.loads(match.group("tts_json")),
            "enabled_languages": langs,
            "pregenerate_deep_dives": match.group("pregenerate_deep_dives") == "true",
            "live_model": match.group("live_model"),
            "live_google_search_enabled": match.group("live_google_search_enabled") == "true",
        }
    return presets


def test_seed_sql_is_idempotent_and_targets_pipeline_configs() -> None:
    assert SEED_SQL_PATH.exists(), f"Missing seed file: {SEED_SQL_PATH}"
    sql = SEED_SQL_PATH.read_text(encoding="utf-8")

    assert "INSERT INTO public.pipeline_configs (" in sql
    assert "ON CONFLICT (name) DO UPDATE SET" in sql
    assert "updated_at = now();" in sql


def test_seed_sql_defines_expected_v1_presets() -> None:
    sql = SEED_SQL_PATH.read_text(encoding="utf-8")
    presets = _parse_seed_presets(sql)

    assert set(presets.keys()) == {"local_m5_default", "local_m4_fast", "cloud_benchmark"}

    active_presets = [name for name, cfg in presets.items() if cfg["is_active"]]
    assert active_presets == ["local_m5_default"]

    # Check schema CHECK constraints for every preset
    for name, cfg in presets.items():
        assert cfg["target_node"] in ALLOWED_TARGET_NODES, f"Invalid target_node for {name}"
        assert cfg["live_model"] in ALLOWED_LIVE_MODELS, f"Invalid live_model for {name}"
        assert cfg["enabled_languages"], f"Empty enabled_languages for {name}"
        assert set(cfg["enabled_languages"]) <= ALLOWED_LANGUAGES
        assert cfg["prompt_preset_id"] == "v1_concise_tech"
        assert cfg["live_google_search_enabled"] is False

        tts = cfg["tts_config_json"]
        assert set(tts.keys()) == {"en", "fr"}, f"Missing EN/FR TTS config for {name}"
        for lang in ("en", "fr"):
            assert set(tts[lang].keys()) == {"provider", "model", "voice"}
            assert all(isinstance(v, str) and v for v in tts[lang].values())

    # Preset-specific invariants from IMPLEMENTATION_PLAN.md Step 1.2.1
    m5 = presets["local_m5_default"]
    assert m5["target_node"] == "m5"
    assert m5["llm_preset"] == "mlx-community/Qwen3.5-27B-MLX-4bit"
    assert m5["tts_config_json"]["en"]["model"] == "kokoro"
    assert m5["tts_config_json"]["fr"]["model"] == "chatterbox"
    assert m5["pregenerate_deep_dives"] is True

    m4 = presets["local_m4_fast"]
    assert m4["target_node"] == "m4"
    assert m4["llm_preset"] == "mlx-community/Qwen3.5-9B-MLX-4bit"
    assert m4["tts_config_json"]["en"]["model"] == "kokoro"
    assert m4["tts_config_json"]["fr"]["model"] == "chatterbox"
    assert m4["pregenerate_deep_dives"] is True

    cloud = presets["cloud_benchmark"]
    assert cloud["target_node"] == "cloud"
    assert cloud["llm_preset"] in {"gemini-3.8-flash", "gemini-4-hydrogen"}
    assert cloud["tts_config_json"]["en"]["provider"] == "gemini"
    assert cloud["tts_config_json"]["fr"]["provider"] == "gemini"
    assert cloud["pregenerate_deep_dives"] is False
