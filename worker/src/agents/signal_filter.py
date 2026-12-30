"""Agent 1 — Language-Agnostic Signal Filter (Phase 3, Step 3.1.2).

Clusters duplicate coverage across sources, drops clickbait/marketing noise,
assigns ``sub_theme`` and ``impact_score`` (1–10), and returns the Top 5–6
distinct topics grounded strictly in the input candidate URLs.
"""

from __future__ import annotations

import json
from collections.abc import Sequence

from src.clients.llm_client import LLMResult, OpenAICompatibleLLMClient
from src.prompts.registry import PromptPreset
from src.schemas import RawArticle, SignalSelectionOutput

DEFAULT_MAX_TOPICS = 6


class SignalFilterError(RuntimeError):
    """Raised when Agent 1 output violates grounding or selection constraints."""


def format_articles_for_triage(articles: Sequence[RawArticle]) -> str:
    """Serialize candidate articles into compact JSON for triage (omits ``full_text``)."""
    entries = [
        {
            "index": idx,
            "source_name": article.source_name,
            "feed_category": article.feed_category,
            "published_at": article.published_at.isoformat(),
            "title": article.title,
            "source_url": article.source_url,
            "raw_excerpt": article.raw_excerpt,
        }
        for idx, article in enumerate(articles, start=1)
    ]
    return json.dumps(entries, ensure_ascii=False, indent=2)


def build_signal_filter_user_prompt(
    articles: Sequence[RawArticle],
    *,
    max_topics: int = DEFAULT_MAX_TOPICS,
) -> str:
    """Build the Agent 1 triage prompt listing all candidate articles."""
    target_cap = min(max_topics, len(articles))
    min_target = min(5, target_cap)
    target_phrase = (
        f"between {min_target} and {target_cap}"
        if min_target < target_cap
        else f"up to {target_cap}"
    )
    payload = format_articles_for_triage(articles)
    return (
        f"Below are {len(articles)} candidate AI news items from the last 36 hours.\n"
        f"Cluster duplicates, discard clickbait or marketing fluff, and select "
        f"{target_phrase} distinct high-signal topics.\n"
        "For every selected topic, copy the exact `source_url` from the candidate list "
        "(do not invent or modify URLs) and assign contiguous 1-based positions.\n\n"
        f"Candidates:\n{payload}"
    )


async def run_signal_filter(
    articles: Sequence[RawArticle],
    *,
    llm_client: OpenAICompatibleLLMClient,
    prompt_preset: PromptPreset,
    max_topics: int = DEFAULT_MAX_TOPICS,
    temperature: float = 0.0,
    max_tokens: int | None = None,
) -> LLMResult[SignalSelectionOutput]:
    """Run Agent 1 (Signal Filter) and verify selected URLs are grounded in input."""
    if not articles:
        raise ValueError("articles must not be empty")
    if max_topics < 1 or max_topics > 6:
        raise ValueError(f"max_topics must be between 1 and 6, got {max_topics}")

    user_prompt = build_signal_filter_user_prompt(articles, max_topics=max_topics)
    result = await llm_client.generate_structured(
        system_prompt=prompt_preset.signal_filter_system,
        user_prompt=user_prompt,
        response_model=SignalSelectionOutput,
        schema_name="signal_selection_output",
        temperature=temperature,
        max_tokens=max_tokens,
    )

    selected_topics = result.data.topics
    if len(selected_topics) > max_topics:
        raise SignalFilterError(
            f"Agent 1 returned {len(selected_topics)} topics, exceeding max_topics={max_topics}"
        )

    allowed_urls = {article.source_url for article in articles}
    for topic in selected_topics:
        if topic.source_url not in allowed_urls:
            raise SignalFilterError(
                f"Agent 1 selected ungrounded source_url not present in candidates: "
                f"{topic.source_url!r}"
            )

    return result
