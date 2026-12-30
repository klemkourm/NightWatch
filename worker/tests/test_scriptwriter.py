"""Unit tests for worker/src/agents/scriptwriter.py (Phase 3, Step 3.1.3)."""

from __future__ import annotations

import json

import httpx
import pytest
import respx
from src.agents import (
    ScriptwriterError,
    build_scriptwriter_user_prompt,
    run_scriptwriter,
)
from src.clients.llm_client import OpenAICompatibleLLMClient
from src.prompts import resolve_prompt_preset
from src.schemas import SelectedTopic

LOCAL_URL = "http://127.0.0.1:8000/v1"


def _topic(position: int = 1) -> SelectedTopic:
    return SelectedTopic(
        position=position,
        working_title="Blockwise 4-bit KV Cache Quantization",
        sub_theme="inference",
        impact_score=8,
        source_url="https://arxiv.org/abs/2612.00001",
        source_name="ArXiv cs.AI",
        raw_excerpt="New quantization method cuts KV cache memory by 45 percent.",
        key_facts=["45% lower KV cache memory", "Minimal perplexity degradation"],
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
            "usage": {"prompt_tokens": 180, "completion_tokens": 190, "total_tokens": 370},
        },
    )


def test_build_scriptwriter_user_prompt_intro_transition_and_no_url() -> None:
    topic_1 = _topic(1)
    p1 = build_scriptwriter_user_prompt(
        topic_1,
        language="en",
        total_topics=5,
        brief_date="2026-12-30",
    )
    assert "Topic 1 of 5" in p1
    assert "2026-12-30" in p1
    assert "greeting" in p1.lower()
    assert "https://arxiv.org/abs/2612.00001" not in p1

    topic_2 = _topic(2)
    p2 = build_scriptwriter_user_prompt(
        topic_2,
        language="fr",
        total_topics=5,
        previous_topic_title="OpenAI ships Model A",
    )
    assert "Topic 2 of 5" in p2
    assert "transition" in p2.lower()
    assert "OpenAI ships Model A" in p2
    assert "`language` field MUST be `fr`" in p2
    assert "https://arxiv.org/abs/2612.00001" not in p2


@pytest.mark.asyncio
async def test_run_scriptwriter_en_and_fr_presets() -> None:
    preset = resolve_prompt_preset("v1_concise_tech")
    client = OpenAICompatibleLLMClient(base_url=LOCAL_URL, api_key="k", model="local-test")

    en_payload: dict[str, object] = {
        "language": "en",
        "title": "Lighter KV Cache on Local GPUs",
        "script_text": (
            "Good morning. Today we start with a practical win for local inference. "
            "Researchers released a blockwise four-bit KV cache quantization method that "
            "reduces memory usage by forty-five percent with minimal quality loss."
        ),
    }
    fr_payload: dict[str, object] = {
        "language": "fr",
        "title": "Cache KV allégé pour l'inférence locale",
        "script_text": (
            "Dans la continuité du sujet précédent, voici une avancée concrète pour "
            "l'inférence locale. Une nouvelle méthode de quantification sur quatre bits "
            "réduit la mémoire du cache de quarante-cinq pour cent."
        ),
    }

    with respx.mock(assert_all_called=True) as mock_router:
        route = mock_router.post(f"{LOCAL_URL}/chat/completions").mock(
            side_effect=[
                _llm_json_response(en_payload),
                _llm_json_response(fr_payload),
            ]
        )
        res_en = await run_scriptwriter(
            _topic(1),
            language="en",
            total_topics=5,
            llm_client=client,
            prompt_preset=preset,
            brief_date="2026-12-30",
        )
        res_fr = await run_scriptwriter(
            _topic(2),
            language="fr",
            total_topics=5,
            llm_client=client,
            prompt_preset=preset,
            previous_topic_title="Lighter KV Cache on Local GPUs",
        )

    sent_en = json.loads(route.calls[0].request.content.decode("utf-8"))
    sent_fr = json.loads(route.calls[1].request.content.decode("utf-8"))
    assert sent_en["messages"][0]["content"] == preset.get_scriptwriter_prompt("en")
    assert sent_fr["messages"][0]["content"] == preset.get_scriptwriter_prompt("fr")
    assert "Chatterbox" in sent_fr["messages"][0]["content"]
    assert res_en.data.language == "en"
    assert res_fr.data.language == "fr"
    assert res_en.data.word_count > 10
    assert res_fr.token_usage.total_tokens == 370


@pytest.mark.asyncio
async def test_run_scriptwriter_validation_repair_and_language_mismatch() -> None:
    preset = resolve_prompt_preset("v1_analytical_tech")
    client = OpenAICompatibleLLMClient(base_url=LOCAL_URL, api_key="k", model="local-test")

    with pytest.raises(ValueError, match="total_topics"):
        await run_scriptwriter(
            _topic(3),
            language="en",
            total_topics=2,
            llm_client=client,
            prompt_preset=preset,
        )

    bad_markdown: dict[str, object] = {
        "language": "en",
        "title": "Bad Script",
        "script_text": "Check **bold text** at https://example.com.",
    }
    fixed_script: dict[str, object] = {
        "language": "en",
        "title": "Clean Script",
        "script_text": "Here is a clean spoken summary with no markdown or links.",
    }
    wrong_lang: dict[str, object] = {
        "language": "en",
        "title": "Wrong Lang",
        "script_text": "English output when French was requested.",
    }

    with respx.mock(assert_all_called=True) as mock_router:
        route = mock_router.post(f"{LOCAL_URL}/chat/completions").mock(
            side_effect=[
                _llm_json_response(bad_markdown),
                _llm_json_response(fixed_script),
                _llm_json_response(wrong_lang),
            ]
        )
        repaired = await run_scriptwriter(
            _topic(1),
            language="en",
            total_topics=1,
            llm_client=client,
            prompt_preset=preset,
        )
        assert repaired.repaired is True
        assert repaired.data.title == "Clean Script"

        with pytest.raises(ScriptwriterError, match="expected 'fr'"):
            await run_scriptwriter(
                _topic(1),
                language="fr",
                total_topics=1,
                llm_client=client,
                prompt_preset=preset,
            )

    assert len(route.calls) == 3
