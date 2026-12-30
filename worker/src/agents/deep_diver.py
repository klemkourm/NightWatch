"""Agent 3 — Multilingual Technical Deep Diver (Phase 3, Step 3.1.4).

Produces oral-ready ``en`` or ``fr`` technical breakdowns (target 280–350 words)
expanding beyond ``script_text`` without repeating its opening sentences
(architecture, metrics, caveats, practical engineering impact).
"""

from __future__ import annotations

import json
import re

from src.clients.llm_client import LLMResult, OpenAICompatibleLLMClient
from src.config import LanguageCode
from src.prompts.registry import PromptPreset
from src.schemas import DeepDiveOutput, SelectedTopic

_LANGUAGE_LABELS: dict[LanguageCode, str] = {
    "en": "English",
    "fr": "French",
}
_SENTENCE_END_RE = re.compile(r"[.!?…]+")
_WHITESPACE_RE = re.compile(r"\s+")
_MIN_OPENING_CHECK_CHARS = 20


class DeepDiverError(RuntimeError):
    """Raised when Agent 3 output violates language or non-repetition constraints."""


def _normalize_for_match(text: str) -> str:
    return _WHITESPACE_RE.sub(" ", text.strip().lower()).strip(" .!?…\"'«»")


def _extract_meaningful_opening(script_text: str) -> str | None:
    """Return the first non-trivial sentence of ``script_text`` for repetition checks."""
    parts = _SENTENCE_END_RE.split(script_text.strip())
    for part in parts:
        normalized = _normalize_for_match(part)
        if len(normalized) >= _MIN_OPENING_CHECK_CHARS:
            return normalized
    return None


def build_deep_diver_user_prompt(
    topic: SelectedTopic,
    *,
    language: LanguageCode,
    script_text: str,
    full_text: str | None = None,
) -> str:
    """Build the Agent 3 prompt using ``full_text`` (8k cap) when available."""
    lang_label = _LANGUAGE_LABELS[language]
    source_body = (full_text.strip() if full_text else "") or topic.raw_excerpt
    topic_payload = {
        "working_title": topic.working_title,
        "sub_theme": topic.sub_theme,
        "source_name": topic.source_name,
        "impact_score": topic.impact_score,
        "key_facts": topic.key_facts,
        "source_material": source_body,
    }
    return (
        f"Language: {lang_label} (`language` field MUST be `{language}`).\n"
        "Target 280 to 350 words of plain spoken technical analysis.\n"
        "Do NOT repeat the opening sentences or recap the brief below; dive straight into "
        "architecture, concrete metrics, caveats/limitations, and practical impact.\n"
        "Zero markdown, zero bullet lists, zero headings, zero raw URLs.\n\n"
        f"Already spoken brief (`script_text`):\n{script_text.strip()}\n\n"
        f"Topic & source material:\n{json.dumps(topic_payload, ensure_ascii=False, indent=2)}"
    )


async def run_deep_diver(
    topic: SelectedTopic,
    *,
    language: LanguageCode,
    script_text: str,
    llm_client: OpenAICompatibleLLMClient,
    prompt_preset: PromptPreset,
    full_text: str | None = None,
    temperature: float = 0.3,
    max_tokens: int | None = None,
) -> LLMResult[DeepDiveOutput]:
    """Run Agent 3 (Deep Diver) and enforce language & non-repetition checks."""
    cleaned_script = script_text.strip()
    if not cleaned_script:
        raise ValueError("script_text must not be empty")

    system_prompt = prompt_preset.get_deep_diver_prompt(language)
    user_prompt = build_deep_diver_user_prompt(
        topic,
        language=language,
        script_text=cleaned_script,
        full_text=full_text,
    )
    result = await llm_client.generate_structured(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        response_model=DeepDiveOutput,
        schema_name="deep_dive_output",
        temperature=temperature,
        max_tokens=max_tokens,
    )

    if result.data.language != language:
        raise DeepDiverError(
            f"Agent 3 returned language {result.data.language!r}, expected {language!r}"
        )

    opening = _extract_meaningful_opening(cleaned_script)
    if opening is not None:
        deep_normalized = _normalize_for_match(result.data.deep_dive_script)
        if opening in deep_normalized:
            raise DeepDiverError(
                "Agent 3 repeated the opening sentence of script_text in deep_dive_script"
            )

    return result
