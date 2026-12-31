"""Unit tests for worker/src/agents/signal_filter.py (Phase 3, Step 3.1.2)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import httpx
import pytest
import respx
from src.agents import (
    SignalFilterError,
    build_signal_filter_user_prompt,
    format_articles_for_triage,
    run_signal_filter,
)
from src.clients.llm_client import OpenAICompatibleLLMClient
from src.prompts import resolve_prompt_preset
from src.schemas import RawArticle

LOCAL_URL = "http://127.0.0.1:8000/v1"
NOW = datetime(2026, 12, 30, 12, 0, 0, tzinfo=UTC)


def _sample_articles() -> list[RawArticle]:
    return [
        RawArticle(
            source_name="OpenAI",
            source_url="https://openai.com/news/model-a",
            title="OpenAI ships Model A",
            published_at=NOW,
            raw_excerpt="Short triage excerpt about Model A benchmarks.",
            full_text="SECRET_FULL_TEXT_ONLY_FOR_DEEP_DIVE",
            feed_category="lab_rss",
        ),
        RawArticle(
            source_name="HackerNews",
            source_url="https://hn.example.org/model-a-discussion",
            title="Model A discussion on HN",
            published_at=NOW,
            raw_excerpt="Duplicate discussion thread covering Model A.",
            feed_category="hn",
        ),
        RawArticle(
            source_name="ArXiv cs.AI",
            source_url="https://arxiv.org/abs/2612.00001",
            title="Blockwise 4-bit KV cache quantization",
            published_at=NOW,
            raw_excerpt="Cuts inference memory by 45% with minimal perplexity loss.",
            feed_category="arxiv",
        ),
    ]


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
            "usage": {"prompt_tokens": 210, "completion_tokens": 115, "total_tokens": 325},
        },
    )


def test_format_and_build_prompt_omit_full_text() -> None:
    articles = _sample_articles()
    formatted = format_articles_for_triage(articles)
    assert "SECRET_FULL_TEXT_ONLY_FOR_DEEP_DIVE" not in formatted
    parsed = json.loads(formatted)
    assert len(parsed) == 3
    assert parsed[0]["source_url"] == "https://openai.com/news/model-a"

    prompt = build_signal_filter_user_prompt(articles, max_topics=6)
    assert "3 candidate AI news items" in prompt
    assert "up to 3" in prompt


@pytest.mark.asyncio
async def test_run_signal_filter_happy_path_and_analytical_preset() -> None:
    articles = _sample_articles()
    preset = resolve_prompt_preset("v1_analytical_tech")
    client = OpenAICompatibleLLMClient(
        base_url=LOCAL_URL,
        api_key="not-needed",
        model="mlx-community/Qwen3.5-9B-MLX-4bit",
    )

    selection_payload: dict[str, object] = {
        "topics": [
            {
                "position": 1,
                "working_title": "OpenAI ships Model A",
                "sub_theme": "model_releases",
                "impact_score": 9,
                "source_url": "https://openai.com/news/model-a",
                "source_name": "OpenAI",
                "raw_excerpt": "Short triage excerpt about Model A benchmarks.",
                "key_facts": ["New benchmark gains reported by OpenAI"],
            },
            {
                "position": 2,
                "working_title": "Blockwise 4-bit KV cache quantization",
                "sub_theme": "inference",
                "impact_score": 8,
                "source_url": "https://arxiv.org/abs/2612.00001",
                "source_name": "ArXiv cs.AI",
                "raw_excerpt": "Cuts inference memory by 45% with minimal perplexity loss.",
                "key_facts": ["45% memory reduction in KV cache"],
            },
        ]
    }

    with respx.mock(assert_all_called=True) as mock_router:
        route = mock_router.post(f"{LOCAL_URL}/chat/completions").mock(
            return_value=_llm_json_response(selection_payload)
        )
        result = await run_signal_filter(
            articles,
            llm_client=client,
            prompt_preset=preset,
            max_topics=5,
        )

    sent = json.loads(route.calls[0].request.content.decode("utf-8"))
    assert sent["messages"][0]["content"] == preset.signal_filter_system
    assert "SECRET_FULL_TEXT_ONLY_FOR_DEEP_DIVE" not in sent["messages"][1]["content"]
    assert sent["response_format"]["json_schema"]["name"] == "signal_selection_output"

    assert len(result.data.topics) == 2
    assert result.data.topics[0].impact_score == 9
    assert result.token_usage.total_tokens == 325
    assert result.latency_ms >= 0


@pytest.mark.asyncio
async def test_run_signal_filter_rejects_invalid_args_and_ungrounded_outputs() -> None:
    articles = _sample_articles()
    preset = resolve_prompt_preset("v1_concise_tech")
    client = OpenAICompatibleLLMClient(base_url=LOCAL_URL, api_key="k", model="local-test")

    with pytest.raises(ValueError, match="must not be empty"):
        await run_signal_filter([], llm_client=client, prompt_preset=preset)
    with pytest.raises(ValueError, match="between 1 and 6"):
        await run_signal_filter(articles, llm_client=client, prompt_preset=preset, max_topics=0)
    with pytest.raises(ValueError, match="between 1 and 6"):
        await run_signal_filter(articles, llm_client=client, prompt_preset=preset, max_topics=7)

    hallucinated_url_payload: dict[str, object] = {
        "topics": [
            {
                "position": 1,
                "working_title": "Hallucinated Post",
                "sub_theme": "models",
                "impact_score": 7,
                "source_url": "https://invented.example.com/fake",
                "source_name": "FakeLab",
                "raw_excerpt": "Invented excerpt.",
                "key_facts": ["Made up fact"],
            }
        ]
    }
    too_many_payload: dict[str, object] = {
        "topics": [
            {
                "position": 1,
                "working_title": "Topic 1",
                "sub_theme": "models",
                "impact_score": 9,
                "source_url": "https://openai.com/news/model-a",
                "source_name": "OpenAI",
                "raw_excerpt": "Excerpt 1",
                "key_facts": ["Fact 1"],
            },
            {
                "position": 2,
                "working_title": "Topic 2",
                "sub_theme": "inference",
                "impact_score": 8,
                "source_url": "https://arxiv.org/abs/2612.00001",
                "source_name": "ArXiv cs.AI",
                "raw_excerpt": "Excerpt 2",
                "key_facts": ["Fact 2"],
            },
        ]
    }

    with respx.mock(assert_all_called=True) as mock_router:
        mock_router.post(f"{LOCAL_URL}/chat/completions").mock(
            side_effect=[
                _llm_json_response(hallucinated_url_payload),
                _llm_json_response(too_many_payload),
            ]
        )
        with pytest.raises(SignalFilterError, match="ungrounded source_url"):
            await run_signal_filter(articles, llm_client=client, prompt_preset=preset)

        with pytest.raises(SignalFilterError, match="exceeding max_topics=1"):
            await run_signal_filter(
                articles,
                llm_client=client,
                prompt_preset=preset,
                max_topics=1,
            )
