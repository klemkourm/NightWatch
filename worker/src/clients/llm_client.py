"""OpenAI-compatible async LLM client with structured JSON & repair retry (Phase 2, Step 2.2.1).

Targets any OpenAI-compatible ``/v1/chat/completions`` endpoint (local ``vllm-mlx``
or cloud Gemini/OpenAI) with zero MLX-specific bindings (ADR-001).

Key behaviors:
- Enforces JSON Schema output via ``response_format`` (``type: "json_schema"``).
- Handles thinking-mode models (e.g., Qwen3.5): optionally sends
  ``chat_template_kwargs: {"enable_thinking": False}`` on local ``vllm-mlx``
  endpoints and always strips ``<think>...</think>`` blocks before JSON parsing.
- Performs 1 automatic repair retry when local/cloud output fails JSON or Pydantic
  schema validation.
- Records end-to-end wall-clock ``latency_ms`` and cumulative ``TokenUsage``.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from src.config import ModelPreset, WorkerSettings
from src.schemas import TokenUsage

T = TypeVar("T", bound=BaseModel)

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)
_CODE_FENCE_RE = re.compile(
    r"^\s*```(?:json)?\s*\n(.*?)\n\s*```\s*$",
    re.IGNORECASE | re.DOTALL,
)


class LLMClientError(RuntimeError):
    """Raised when an LLM HTTP request fails or structured output cannot be repaired."""


@dataclass(frozen=True)
class LLMResult(Generic[T]):
    """Validated structured LLM response with latency and token telemetry."""

    data: T
    model: str
    latency_ms: int
    token_usage: TokenUsage
    attempts: int
    raw_content: str

    @property
    def repaired(self) -> bool:
        """Return True when a malformed initial output required a repair retry."""
        return self.attempts > 1


def strip_thinking_blocks(text: str) -> str:
    """Remove ``<think>...</think>`` reasoning blocks emitted by thinking-mode models."""
    return _THINK_BLOCK_RE.sub("", text).strip()


def extract_json_text(text: str) -> str:
    """Strip optional outer markdown code fences around a JSON payload."""
    cleaned = strip_thinking_blocks(text)
    fence_match = _CODE_FENCE_RE.match(cleaned)
    if fence_match:
        return fence_match.group(1).strip()
    return cleaned


def _build_response_format(
    response_model: type[BaseModel],
    schema_name: str | None = None,
) -> dict[str, Any]:
    name = schema_name or response_model.__name__
    return {
        "type": "json_schema",
        "json_schema": {
            "name": name,
            "strict": True,
            "schema": response_model.model_json_schema(),
        },
    }


def _extract_content(payload: dict[str, Any]) -> str:
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise LLMClientError(f"Malformed /chat/completions response: missing 'choices': {payload}")
    first = choices[0]
    message = first.get("message") if isinstance(first, dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str):
        raise LLMClientError(
            "Malformed /chat/completions response: expected string message content, "
            f"got {content!r}"
        )
    return content


def _extract_usage(payload: dict[str, Any]) -> tuple[int, int]:
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        return 0, 0
    prompt_raw = usage.get("prompt_tokens", 0)
    completion_raw = usage.get("completion_tokens", 0)
    prompt_tokens = prompt_raw if isinstance(prompt_raw, int) and prompt_raw >= 0 else 0
    completion_tokens = (
        completion_raw if isinstance(completion_raw, int) and completion_raw >= 0 else 0
    )
    return prompt_tokens, completion_tokens


def _build_repair_prompt(error_message: str, response_model: type[BaseModel]) -> str:
    schema_json = json.dumps(response_model.model_json_schema(), ensure_ascii=False)
    return (
        "Your previous response did not validate against the required JSON schema.\n"
        f"Validation error: {error_message}\n"
        "Return ONLY a single valid JSON object matching this exact schema, "
        "with no markdown fences, no commentary, and no thinking tags:\n"
        f"{schema_json}"
    )


class OpenAICompatibleLLMClient:
    """Async client wrapping OpenAI-compatible ``/v1/chat/completions`` endpoints."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        is_thinking_model: bool = False,
        send_enable_thinking_flag: bool | None = None,
        timeout_sec: float = 120.0,
        max_json_retries: int = 1,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        normalized_url = base_url.strip().rstrip("/")
        if not normalized_url.startswith(("http://", "https://")):
            raise ValueError(f"base_url must start with http:// or https://, got {base_url!r}")
        if not api_key.strip():
            raise ValueError("api_key must not be empty")
        if not model.strip():
            raise ValueError("model must not be empty")
        if timeout_sec <= 0:
            raise ValueError("timeout_sec must be > 0")
        if max_json_retries < 0:
            raise ValueError("max_json_retries must be >= 0")

        self._base_url = normalized_url
        self._api_key = api_key.strip()
        self._model = model.strip()
        self._is_thinking_model = is_thinking_model
        self._send_enable_thinking_flag = (
            is_thinking_model if send_enable_thinking_flag is None else send_enable_thinking_flag
        )
        self._timeout_sec = timeout_sec
        self._max_json_retries = max_json_retries
        self._external_client = client

    @classmethod
    def from_preset(
        cls,
        settings: WorkerSettings,
        preset: ModelPreset,
        *,
        max_json_retries: int = 1,
        client: httpx.AsyncClient | None = None,
    ) -> OpenAICompatibleLLMClient:
        """Build a client configured from ``WorkerSettings`` and a ``ModelPreset``."""
        base_url, api_key = settings.resolve_llm_endpoint(preset)
        return cls(
            base_url=base_url,
            api_key=api_key,
            model=preset.model_id,
            is_thinking_model=preset.is_thinking_model,
            send_enable_thinking_flag=(
                preset.is_thinking_model and preset.base_url_kind == "local_mlx"
            ),
            timeout_sec=settings.http_timeout_sec,
            max_json_retries=max_json_retries,
            client=client,
        )

    @property
    def model(self) -> str:
        """Return the configured model identifier."""
        return self._model

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

    async def _post_chat_completions(self, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{self._base_url}/chat/completions"
        if self._external_client is not None:
            resp = await self._external_client.post(url, headers=self._headers(), json=payload)
        else:
            async with httpx.AsyncClient(timeout=self._timeout_sec) as client:
                resp = await client.post(url, headers=self._headers(), json=payload)

        if resp.status_code != 200:
            raise LLMClientError(
                f"LLM request to {url} failed for model {self._model!r} "
                f"(HTTP {resp.status_code}): {resp.text[:500]}"
            )

        try:
            data = resp.json()
        except ValueError as exc:
            raise LLMClientError(f"LLM returned non-JSON HTTP body: {exc}") from exc

        if not isinstance(data, dict):
            raise LLMClientError(f"Expected JSON object from /chat/completions, got {type(data)}")
        return data

    async def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        schema_name: str | None = None,
        temperature: float = 0.0,
        max_tokens: int | None = None,
        disable_thinking: bool | None = None,
    ) -> LLMResult[T]:
        """Generate and validate a Pydantic-typed JSON response with repair retry."""
        messages: list[dict[str, str]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        response_format = _build_response_format(response_model, schema_name=schema_name)
        use_disable_thinking = (
            self._send_enable_thinking_flag if disable_thinking is None else disable_thinking
        )

        total_prompt_tokens = 0
        total_completion_tokens = 0
        last_error = ""
        last_raw = ""
        total_attempts = 1 + self._max_json_retries
        started = time.perf_counter()

        for attempt in range(1, total_attempts + 1):
            payload: dict[str, Any] = {
                "model": self._model,
                "temperature": temperature,
                "messages": messages,
                "response_format": response_format,
            }
            if max_tokens is not None:
                payload["max_tokens"] = max_tokens
            if use_disable_thinking:
                payload["chat_template_kwargs"] = {"enable_thinking": False}

            body = await self._post_chat_completions(payload)
            prompt_toks, completion_toks = _extract_usage(body)
            total_prompt_tokens += prompt_toks
            total_completion_tokens += completion_toks

            raw_content = _extract_content(body)
            cleaned_content = extract_json_text(raw_content)
            last_raw = cleaned_content

            try:
                parsed = response_model.model_validate_json(cleaned_content)
            except (ValidationError, json.JSONDecodeError) as exc:
                last_error = str(exc)
                if attempt < total_attempts:
                    messages.append({"role": "assistant", "content": raw_content})
                    messages.append(
                        {
                            "role": "user",
                            "content": _build_repair_prompt(last_error, response_model),
                        }
                    )
                    continue
                raise LLMClientError(
                    f"Model {self._model!r} failed to produce valid {response_model.__name__} "
                    f"JSON after {attempt} attempt(s): {last_error}"
                ) from exc

            latency_ms = int(round((time.perf_counter() - started) * 1000))
            return LLMResult(
                data=parsed,
                model=self._model,
                latency_ms=latency_ms,
                token_usage=TokenUsage(
                    prompt_tokens=total_prompt_tokens,
                    completion_tokens=total_completion_tokens,
                ),
                attempts=attempt,
                raw_content=cleaned_content,
            )

        raise LLMClientError(  # pragma: no cover
            f"Model {self._model!r} exhausted retries for {response_model.__name__}: "
            f"{last_error} (last={last_raw!r})"
        )
