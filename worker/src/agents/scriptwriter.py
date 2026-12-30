"""Agent 2 — Multilingual Oral Scriptwriter (Phase 3, Step 3.1.3).

Produces oral-ready ``en`` or ``fr`` scripts (target 120–160 words/topic, zero
markdown/URLs/lists, intro on topic 1, natural transitions on topics 2–N).
"""

from __future__ import annotations

import json

from src.clients.llm_client import LLMResult, OpenAICompatibleLLMClient
from src.config import LanguageCode
from src.prompts.registry import PromptPreset
from src.schemas import OralScriptOutput, SelectedTopic

_LANGUAGE_LABELS: dict[LanguageCode, str] = {
    "en": "English",
    "fr": "French",
}


class ScriptwriterError(RuntimeError):
    """Raised when Agent 2 output violates language or framing constraints."""


def build_scriptwriter_user_prompt(
    topic: SelectedTopic,
    *,
    language: LanguageCode,
    total_topics: int,
    previous_topic_title: str | None = None,
    brief_date: str | None = None,
) -> str:
    """Build the Agent 2 user prompt without leaking raw URLs into spoken text."""
    lang_label = _LANGUAGE_LABELS[language]
    if topic.position == 1:
        date_note = f" for {brief_date}" if brief_date else ""
        opening_instruction = (
            f"This is Topic 1 of {total_topics}. Open with a brief, natural daily-brief "
            f"greeting{date_note} before introducing the story."
        )
    else:
        prev_clause = (
            f" from the previous topic ({previous_topic_title!r})"
            if previous_topic_title
            else " from the previous topic"
        )
        opening_instruction = (
            f"This is Topic {topic.position} of {total_topics}. Open with a smooth "
            f"one-sentence transition{prev_clause}."
        )

    topic_payload = {
        "position": topic.position,
        "working_title": topic.working_title,
        "sub_theme": topic.sub_theme,
        "source_name": topic.source_name,
        "impact_score": topic.impact_score,
        "key_facts": topic.key_facts,
        "raw_excerpt": topic.raw_excerpt,
    }
    return (
        f"Language: {lang_label} (`language` field MUST be `{language}`).\n"
        f"{opening_instruction}\n"
        "Target 120 to 160 words of plain spoken text. Do not include markdown, "
        "bullet lists, headings, or URLs.\n\n"
        f"Topic:\n{json.dumps(topic_payload, ensure_ascii=False, indent=2)}"
    )


async def run_scriptwriter(
    topic: SelectedTopic,
    *,
    language: LanguageCode,
    total_topics: int,
    llm_client: OpenAICompatibleLLMClient,
    prompt_preset: PromptPreset,
    previous_topic_title: str | None = None,
    brief_date: str | None = None,
    temperature: float = 0.3,
    max_tokens: int | None = None,
) -> LLMResult[OralScriptOutput]:
    """Run Agent 2 (Scriptwriter) for a single topic and target language."""
    if total_topics < 1 or topic.position > total_topics:
        raise ValueError(
            f"total_topics ({total_topics}) must be >= 1 and >= topic.position ({topic.position})"
        )

    system_prompt = prompt_preset.get_scriptwriter_prompt(language)
    user_prompt = build_scriptwriter_user_prompt(
        topic,
        language=language,
        total_topics=total_topics,
        previous_topic_title=previous_topic_title,
        brief_date=brief_date,
    )
    result = await llm_client.generate_structured(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        response_model=OralScriptOutput,
        schema_name="oral_script_output",
        temperature=temperature,
        max_tokens=max_tokens,
    )

    if result.data.language != language:
        raise ScriptwriterError(
            f"Agent 2 returned language {result.data.language!r}, expected {language!r}"
        )

    return result
