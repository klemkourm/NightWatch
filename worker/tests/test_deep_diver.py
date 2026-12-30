"""Unit tests for worker/src/agents/deep_diver.py (Phase 3, Step 3.1.4)."""

from __future__ import annotations

import json

import httpx
import pytest
import respx
from src.agents import (
    DeepDiverError,
    build_deep_diver_user_prompt,
    run_deep_diver,
)
from src.clients.llm_client import OpenAICompatibleLLMClient
from src.prompts import resolve_prompt_preset
from src.schemas import SelectedTopic

LOCAL_URL = "http://127.0.0.1:8000/v1"


def _topic() -> SelectedTopic:
    return SelectedTopic(
        position=1,
        working_title="Blockwise 4-bit KV Cache Quantization",
        sub_theme="inference",
        impact_score=8,
        source_url="https://arxiv.org/abs/2612.00001",
        source_name="ArXiv cs.AI",
        raw_excerpt="Short triage excerpt.",
        key_facts=["45% lower KV cache memory", "Tested on Llama and Qwen models"],
    )


def _llm_json_response(payload: dict[str, object]) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": json.dumps(payload)},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 310, "completion_tokens": 410, "total_tokens": 720},
        },
    )


def test_build_deep_diver_prompt_prefers_full_text_and_omits_url() -> None:
    with_full = build_deep_diver_user_prompt(
        _topic(),
        language="en",
        script_text="Good morning. Researchers cut KV cache memory.",
        full_text="Detailed 8000-char architectural breakdown from the paper.",
    )
    assert "Detailed 8000-char architectural breakdown" in with_full
    assert "Short triage excerpt." not in with_full
    assert "https://arxiv.org/abs/2612.00001" not in with_full

    fallback = build_deep_diver_user_prompt(
        _topic(),
        language="fr",
        script_text="Bonjour. Voici la synthèse du jour.",
        full_text=None,
    )
    assert "Short triage excerpt." in fallback
    assert "`language` field MUST be `fr`" in fallback


@pytest.mark.asyncio
async def test_run_deep_diver_en_and_fr_happy_paths() -> None:
    preset = resolve_prompt_preset("v1_analytical_tech")
    client = OpenAICompatibleLLMClient(base_url=LOCAL_URL, api_key="k", model="local-test")
    brief_en = "Good morning. Researchers released a new four-bit cache compression scheme."
    brief_fr = "Bonjour. Les chercheurs ont publié une nouvelle méthode de compression quatre bits."

    en_payload: dict[str, object] = {
        "language": "en",
        "deep_dive_script": (
            "Under the hood, the kernel groups keys and values into sixty-four token blocks "
            "and stores one FP16 scale factor per block. Benchmarks across thirty-two thousand "
            "token contexts show stable accuracy while exposing latency overhead on tiny batches."
        ),
    }
    fr_payload: dict[str, object] = {
        "language": "fr",
        "deep_dive_script": (
            "Sous le capot, le noyau regroupe clés et valeurs par blocs de soixante-quatre "
            "jetons avec un facteur d'échelle en seize bits par bloc. Les tests sur de longs "
            "contextes restent stables mais révèlent un léger surcoût sur les petits lots."
        ),
    }

    with respx.mock(assert_all_called=True) as mock_router:
        route = mock_router.post(f"{LOCAL_URL}/chat/completions").mock(
            side_effect=[
                _llm_json_response(en_payload),
                _llm_json_response(fr_payload),
            ]
        )
        res_en = await run_deep_diver(
            _topic(),
            language="en",
            script_text=brief_en,
            full_text="Full architecture details.",
            llm_client=client,
            prompt_preset=preset,
        )
        res_fr = await run_deep_diver(
            _topic(),
            language="fr",
            script_text=brief_fr,
            llm_client=client,
            prompt_preset=preset,
        )

    sent_en = json.loads(route.calls[0].request.content.decode("utf-8"))
    sent_fr = json.loads(route.calls[1].request.content.decode("utf-8"))
    assert sent_en["messages"][0]["content"] == preset.get_deep_diver_prompt("en")
    assert sent_fr["messages"][0]["content"] == preset.get_deep_diver_prompt("fr")
    assert res_en.data.language == "en"
    assert res_fr.data.language == "fr"
    assert res_en.token_usage.total_tokens == 720


@pytest.mark.asyncio
async def test_run_deep_diver_validation_language_and_repetition_guards() -> None:
    preset = resolve_prompt_preset("v1_concise_tech")
    client = OpenAICompatibleLLMClient(base_url=LOCAL_URL, api_key="k", model="local-test")

    with pytest.raises(ValueError, match="script_text must not be empty"):
        await run_deep_diver(
            _topic(),
            language="en",
            script_text="   ",
            llm_client=client,
            prompt_preset=preset,
        )

    opening = "Blockwise quantization cuts key-value cache memory nearly in half."
    wrong_lang: dict[str, object] = {
        "language": "en",
        "deep_dive_script": "Architectural details provided in English instead of French.",
    }
    repetitive: dict[str, object] = {
        "language": "en",
        "deep_dive_script": f"{opening} Now let us inspect the block layout in more detail.",
    }
    short_only: dict[str, object] = {
        "language": "en",
        "deep_dive_script": (
            "Hello. Diving straight into kernel fusion and memory bandwidth limits."
        ),
    }

    with respx.mock(assert_all_called=True) as mock_router:
        mock_router.post(f"{LOCAL_URL}/chat/completions").mock(
            side_effect=[
                _llm_json_response(wrong_lang),
                _llm_json_response(repetitive),
                _llm_json_response(short_only),
            ]
        )
        with pytest.raises(DeepDiverError, match="expected 'fr'"):
            await run_deep_diver(
                _topic(),
                language="fr",
                script_text=opening,
                llm_client=client,
                prompt_preset=preset,
            )

        with pytest.raises(DeepDiverError, match="repeated the opening sentence"):
            await run_deep_diver(
                _topic(),
                language="en",
                script_text=opening,
                llm_client=client,
                prompt_preset=preset,
            )

        ok_short = await run_deep_diver(
            _topic(),
            language="en",
            script_text="Hello. Hi.",
            llm_client=client,
            prompt_preset=preset,
        )
        assert ok_short.data.word_count > 5
