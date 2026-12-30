"""Unit tests for worker/src/prompts/registry.py (Phase 3, Step 3.1.1)."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest
from src.config import DEFAULT_PIPELINE_PRESETS
from src.prompts import (
    DEFAULT_PROMPT_PRESET_ID,
    PROMPT_PRESET_REGISTRY,
    list_prompt_presets,
    resolve_prompt_preset,
)


def test_registry_contains_expected_v1_presets_and_matches_config() -> None:
    assert set(PROMPT_PRESET_REGISTRY) == {"v1_concise_tech", "v1_analytical_tech"}
    assert DEFAULT_PROMPT_PRESET_ID == "v1_concise_tech"

    ordered = list_prompt_presets()
    assert [preset.preset_id for preset in ordered] == [
        "v1_analytical_tech",
        "v1_concise_tech",
    ]

    for pipeline_preset in DEFAULT_PIPELINE_PRESETS.values():
        assert pipeline_preset.prompt_preset_id in PROMPT_PRESET_REGISTRY


def test_resolve_prompt_preset_and_immutability() -> None:
    concise = resolve_prompt_preset("v1_concise_tech")
    assert concise.version == "v1"
    assert concise.label == "V1 Concise Tech"

    with pytest.raises(FrozenInstanceError):
        concise.version = "v2"  # type: ignore[misc]

    with pytest.raises(KeyError, match="Unknown prompt preset"):
        resolve_prompt_preset("v99_unknown")


def test_presets_enforce_multilingual_oral_and_deep_dive_invariants() -> None:
    concise = resolve_prompt_preset("v1_concise_tech")
    analytical = resolve_prompt_preset("v1_analytical_tech")

    # Distinct prompt bundles per preset (not copy-paste duplicates)
    assert concise.signal_filter_system != analytical.signal_filter_system
    assert concise.get_scriptwriter_prompt("en") != analytical.get_scriptwriter_prompt("en")
    assert concise.get_scriptwriter_prompt("fr") != analytical.get_scriptwriter_prompt("fr")
    assert concise.get_deep_diver_prompt("en") != analytical.get_deep_diver_prompt("en")
    assert concise.get_deep_diver_prompt("fr") != analytical.get_deep_diver_prompt("fr")

    for preset in list_prompt_presets():
        assert "5" in preset.signal_filter_system and "6" in preset.signal_filter_system
        assert "impact_score" in preset.signal_filter_system
        assert "JSON" in preset.signal_filter_system

        # Scriptwriter EN & FR
        en_script = preset.get_scriptwriter_prompt("en")
        fr_script = preset.get_scriptwriter_prompt("fr")
        assert "120" in en_script and "160" in en_script
        assert "120" in fr_script and "160" in fr_script
        assert "markdown" in en_script.lower()
        assert "markdown" in fr_script.lower()
        assert "prononciation" in fr_script.lower()
        assert "Chatterbox" in fr_script

        # Deep Diver EN & FR
        en_deep = preset.get_deep_diver_prompt("en")
        fr_deep = preset.get_deep_diver_prompt("fr")
        assert "280" in en_deep and "350" in en_deep
        assert "280" in fr_deep and "350" in fr_deep
        assert "script_text" in en_deep and "script_text" in fr_deep
        assert "repeat" in en_deep.lower()
        assert "répète" in fr_deep.lower()
        assert "prononciation" in fr_deep.lower()
