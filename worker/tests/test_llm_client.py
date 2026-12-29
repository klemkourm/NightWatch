"""Unit tests for worker/src/clients/llm_client.py (Phase 2, Step 2.2.1)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
import respx
from pydantic import BaseModel, Field, SecretStr
from src.clients.llm_client import (
    LLMClientError,
    OpenAICompatibleLLMClient,
    extract_json_text,
    strip_thinking_blocks,
)
from src.config import WorkerSettings, resolve_model_preset

LOCAL_URL = "http://127.0.0.1:8000/v1"
CLOUD_URL = "https://generativelanguage.googleapis.com/v1beta/openai"


class SampleSummary(BaseModel):
    title: str = Field(min_length=3)
    score: int = Field(ge=1, le=10)


def _chat_response(
    content: Any,
    *,
    prompt_tokens: int = 100,
    completion_tokens: int = 50,
    include_usage: bool = True,
) -> httpx.Response:
    body: dict[str, Any] = {
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ]
    }
    if include_usage:
        body["usage"] = {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        }
    return httpx.Response(200, json=body)


def test_init_validation_and_thinking_strip_helpers() -> None:
    with pytest.raises(ValueError, match="http:// or https://"):
        OpenAICompatibleLLMClient(base_url="ftp://bad", api_key="k", model="m")
    with pytest.raises(ValueError, match="api_key"):
        OpenAICompatibleLLMClient(base_url=LOCAL_URL, api_key="   ", model="m")
    with pytest.raises(ValueError, match="model"):
        OpenAICompatibleLLMClient(base_url=LOCAL_URL, api_key="k", model="")
    with pytest.raises(ValueError, match="timeout_sec"):
        OpenAICompatibleLLMClient(base_url=LOCAL_URL, api_key="k", model="m", timeout_sec=0)
    with pytest.raises(ValueError, match="max_json_retries"):
        OpenAICompatibleLLMClient(base_url=LOCAL_URL, api_key="k", model="m", max_json_retries=-1)

    thought = '<think>\nLet me analyze.\n</think>\n```json\n{"title": "Hi!", "score": 7}\n```'
    assert strip_thinking_blocks(thought).startswith("```json")
    assert extract_json_text(thought) == '{"title": "Hi!", "score": 7}'
    assert extract_json_text('{"title": "Plain", "score": 5}') == '{"title": "Plain", "score": 5}'


@pytest.mark.asyncio
async def test_from_preset_local_thinking_model_sends_enable_thinking_false() -> None:
    settings = WorkerSettings(
        _env_file=None,  # type: ignore[call-arg]
        supabase_url="http://127.0.0.1:54321",
        supabase_service_role_key=SecretStr("service-key"),
        node_id="m4",
        local_mlx_base_url=LOCAL_URL,
    )
    preset = resolve_model_preset("mlx-community/Qwen3.5-9B-MLX-4bit")
    client = OpenAICompatibleLLMClient.from_preset(settings, preset)
    assert client.model == "mlx-community/Qwen3.5-9B-MLX-4bit"

    raw_output = '<think>internal reasoning</think>{"title": "Qwen Update", "score": 9}'
    with respx.mock(assert_all_called=True) as mock_router:
        route = mock_router.post(f"{LOCAL_URL}/chat/completions").mock(
            return_value=_chat_response(raw_output, prompt_tokens=120, completion_tokens=30)
        )
        result = await client.generate_structured(
            system_prompt="Return JSON.",
            user_prompt="Summarize.",
            response_model=SampleSummary,
            schema_name="sample_summary",
            max_tokens=256,
        )

    sent_payload = json.loads(route.calls[0].request.content.decode("utf-8"))
    assert sent_payload["model"] == "mlx-community/Qwen3.5-9B-MLX-4bit"
    assert sent_payload["chat_template_kwargs"] == {"enable_thinking": False}
    assert sent_payload["max_tokens"] == 256
    assert sent_payload["response_format"]["type"] == "json_schema"
    assert sent_payload["response_format"]["json_schema"]["name"] == "sample_summary"
    assert sent_payload["response_format"]["json_schema"]["strict"] is True

    assert result.data == SampleSummary(title="Qwen Update", score=9)
    assert result.attempts == 1
    assert result.repaired is False
    assert result.latency_ms >= 0
    assert result.token_usage.prompt_tokens == 120
    assert result.token_usage.completion_tokens == 30
    assert result.raw_content == '{"title": "Qwen Update", "score": 9}'


@pytest.mark.asyncio
async def test_from_preset_cloud_omits_enable_thinking_flag() -> None:
    settings = WorkerSettings(
        _env_file=None,  # type: ignore[call-arg]
        supabase_url="http://127.0.0.1:54321",
        supabase_service_role_key=SecretStr("service-key"),
        node_id="cloud",
        gemini_api_key=SecretStr("gem-secret"),
    )
    preset = resolve_model_preset("gemini-3.8-flash")
    async with httpx.AsyncClient() as external_client:
        client = OpenAICompatibleLLMClient.from_preset(settings, preset, client=external_client)
        with respx.mock(assert_all_called=True) as mock_router:
            route = mock_router.post(f"{CLOUD_URL}/chat/completions").mock(
                return_value=_chat_response(
                    '{"title": "Cloud OK", "score": 8}',
                    include_usage=False,
                )
            )
            result = await client.generate_structured(
                system_prompt="Return JSON.",
                user_prompt="Summarize.",
                response_model=SampleSummary,
            )

    sent_payload = json.loads(route.calls[0].request.content.decode("utf-8"))
    assert "chat_template_kwargs" not in sent_payload
    assert route.calls[0].request.headers["Authorization"] == "Bearer gem-secret"
    assert result.data == SampleSummary(title="Cloud OK", score=8)
    assert result.token_usage.total_tokens == 0


@pytest.mark.asyncio
async def test_malformed_json_triggers_single_repair_retry_and_accumulates_tokens() -> None:
    client = OpenAICompatibleLLMClient(
        base_url=LOCAL_URL,
        api_key="not-needed",
        model="mlx-community/Qwen3.5-9B-MLX-4bit",
        max_json_retries=1,
    )

    with respx.mock(assert_all_called=True) as mock_router:
        route = mock_router.post(f"{LOCAL_URL}/chat/completions").mock(
            side_effect=[
                _chat_response(
                    '{"title": "No", "score": 99}',
                    prompt_tokens=100,
                    completion_tokens=20,
                ),
                _chat_response(
                    '{"title": "Fixed Title", "score": 8}',
                    prompt_tokens=150,
                    completion_tokens=25,
                ),
            ]
        )
        result = await client.generate_structured(
            system_prompt="Return JSON.",
            user_prompt="Summarize.",
            response_model=SampleSummary,
        )

    assert len(route.calls) == 2
    retry_payload = json.loads(route.calls[1].request.content.decode("utf-8"))
    assert retry_payload["messages"][-2]["role"] == "assistant"
    assert retry_payload["messages"][-1]["role"] == "user"
    assert "Validation error:" in retry_payload["messages"][-1]["content"]

    assert result.data == SampleSummary(title="Fixed Title", score=8)
    assert result.attempts == 2
    assert result.repaired is True
    assert result.token_usage.prompt_tokens == 250
    assert result.token_usage.completion_tokens == 45


@pytest.mark.asyncio
async def test_exhausted_json_retries_raise_llm_client_error() -> None:
    client = OpenAICompatibleLLMClient(
        base_url=LOCAL_URL,
        api_key="not-needed",
        model="local-test",
        max_json_retries=1,
    )
    with respx.mock(assert_all_called=True) as mock_router:
        route = mock_router.post(f"{LOCAL_URL}/chat/completions").mock(
            side_effect=[
                _chat_response("not json at all"),
                _chat_response("{still broken"),
            ]
        )
        with pytest.raises(LLMClientError, match="after 2 attempt"):
            await client.generate_structured(
                system_prompt="Return JSON.",
                user_prompt="Summarize.",
                response_model=SampleSummary,
            )

    assert len(route.calls) == 2


@pytest.mark.asyncio
async def test_http_and_envelope_errors_raise_llm_client_error() -> None:
    client = OpenAICompatibleLLMClient(base_url=LOCAL_URL, api_key="k", model="local-test")

    with respx.mock(assert_all_called=True) as mock_router:
        mock_router.post(f"{LOCAL_URL}/chat/completions").mock(
            side_effect=[
                httpx.Response(503, text="overloaded"),
                httpx.Response(200, text="not-json-body"),
                httpx.Response(200, json=["unexpected-list"]),
                httpx.Response(200, json={"choices": []}),
                httpx.Response(200, json={"choices": [{"message": {"content": None}}]}),
            ]
        )
        for match in (
            "HTTP 503",
            "non-JSON HTTP body",
            "Expected JSON object",
            "missing 'choices'",
            "expected string message content",
        ):
            with pytest.raises(LLMClientError, match=match):
                await client.generate_structured(
                    system_prompt="sys",
                    user_prompt="user",
                    response_model=SampleSummary,
                )
