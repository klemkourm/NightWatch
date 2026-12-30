"""Unit tests for worker/src/collector.py (Phase 2, Step 2.3.1)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from src.collector import (
    DEEP_DIVE_FULL_TEXT_MAX_CHARS,
    DEFAULT_CATEGORY_QUOTAS,
    DEFAULT_RSS_FEEDS,
    HN_API_BASE_URL,
    TRIAGE_EXCERPT_MAX_CHARS,
    FeedItemCandidate,
    FeedSource,
    SourceCollector,
    apply_category_quotas,
    extract_body_from_html,
    is_ai_relevant,
    normalize_url,
    parse_feed_xml,
    parse_timestamp,
)

NOW = datetime(2026, 12, 29, 12, 0, 0, tzinfo=UTC)


def _rss_xml(items: list[tuple[str, str, str, str]]) -> str:
    body = "".join(
        f"<item><title>{title}</title><link>{link}</link>"
        f"<pubDate>{pub}</pubDate><description>{desc}</description></item>"
        for title, link, pub, desc in items
    )
    return (
        f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>{body}</channel></rss>'
    )


def _atom_xml(entries: list[tuple[str, str, str, str]]) -> str:
    body = "".join(
        f'<entry><title>{title}</title><link rel="alternate" href="{link}"/>'
        f"<published>{pub}</published><summary>{summary}</summary></entry>"
        for title, link, pub, summary in entries
    )
    return f'<?xml version="1.0" encoding="UTF-8"?><feed xmlns="http://www.w3.org/2005/Atom">{body}</feed>'


def test_default_rss_feeds_cover_all_required_v1_sources() -> None:
    names = {feed.name for feed in DEFAULT_RSS_FEEDS}
    assert names == {
        "OpenAI",
        "Anthropic News",
        "Anthropic Research",
        "Google DeepMind",
        "Hugging Face",
        "Mistral",
        "ArXiv cs.AI",
        "ArXiv cs.CL",
        "Simon Willison",
    }
    by_name = {feed.name: feed for feed in DEFAULT_RSS_FEEDS}
    assert "alan-turing-institute/ai-rss-feeds" in by_name["Anthropic News"].url
    assert "alan-turing-institute/ai-rss-feeds" in by_name["Anthropic Research"].url
    assert "alan-turing-institute/ai-rss-feeds" in by_name["Mistral"].url


def test_normalize_url_strips_tracking_params_fragments_and_trailing_slashes() -> None:
    url_a = (
        "HTTPS://OpenAI.com:443/news/new-model/?utm_source=hn&b=2&fbclid=xyz&a=1&ref=top#section-1"
    )
    url_b = "https://openai.com/news/new-model?a=1&b=2&utm_medium=social"
    assert normalize_url(url_a) == "https://openai.com/news/new-model?a=1&b=2"
    assert normalize_url(url_a) == normalize_url(url_b)

    assert normalize_url("http://example.com:80/") == "http://example.com/"
    assert normalize_url("http://example.com:8080/path/") == "http://example.com:8080/path"

    with pytest.raises(ValueError, match="Unsupported or invalid HTTP URL"):
        normalize_url("ftp://example.com/file")
    with pytest.raises(ValueError, match="Unsupported or invalid HTTP URL"):
        normalize_url("not-a-url")


def test_ai_keyword_filter_and_timestamp_parsing() -> None:
    assert is_ai_relevant("Qwen3.5 4-bit MLX quantization benchmark on Apple Silicon")
    assert is_ai_relevant("Anthropic releases new Claude reasoning model")
    assert not is_ai_relevant("How to bake sourdough bread in a Dutch oven")
    assert not is_ai_relevant("Email client written in Rust")

    assert parse_timestamp("2026-12-29T10:00:00Z") == datetime(2026, 12, 29, 10, 0, tzinfo=UTC)
    assert parse_timestamp("Tue, 29 Dec 2026 10:00:00 GMT") == datetime(
        2026, 12, 29, 10, 0, tzinfo=UTC
    )
    assert parse_timestamp("not-a-date") is None
    assert parse_timestamp("") is None


def test_parse_feed_xml_rss_atom_and_malformed() -> None:
    rss_src = FeedSource(name="OpenAI", url="https://openai.com/news/rss.xml", category="lab_rss")
    rss_items = parse_feed_xml(
        _rss_xml(
            [
                (
                    "Model &amp; Safety",
                    "https://openai.com/news/m1",
                    "Tue, 29 Dec 2026 09:00:00 GMT",
                    "<p>Key <b>update</b></p>",
                )
            ]
        ),
        rss_src,
    )
    assert len(rss_items) == 1
    assert rss_items[0].title == "Model & Safety"
    assert rss_items[0].summary == "Key update"

    atom_src = FeedSource(
        name="Simon Willison", url="https://simonwillison.net/atom/everything/", category="blog"
    )
    atom_items = parse_feed_xml(
        _atom_xml(
            [
                (
                    "Local LLM notes",
                    "https://simonwillison.net/2026/Dec/29/llm/",
                    "2026-12-29T08:00:00Z",
                    "Notes on local inference.",
                )
            ]
        ),
        atom_src,
    )
    assert len(atom_items) == 1
    assert atom_items[0].source_url == "https://simonwillison.net/2026/Dec/29/llm/"

    with pytest.raises(ValueError, match="Malformed XML"):
        parse_feed_xml("<rss><unclosed>", rss_src)


def test_extract_body_from_html_uses_real_trafilatura() -> None:
    long_para = (
        "Local Apple Silicon inference with four-bit quantization reduces memory bandwidth. "
    )
    html_doc = (
        "<html><head><title>MLX Benchmarks</title></head><body>"
        "<nav>Home | About</nav>"
        f"<article><h1>MLX Benchmarks</h1><p>{long_para * 10}</p></article>"
        "</body></html>"
    )
    extracted = extract_body_from_html(html_doc)
    assert extracted is not None
    assert "four-bit quantization" in extracted
    assert extract_body_from_html("   ") is None


@pytest.mark.asyncio
async def test_collector_resilience_dedup_window_caps_and_timeout_fallback() -> None:
    good_feed = FeedSource(name="OpenAI", url="https://openai.com/news/rss.xml", category="lab_rss")
    broken_http_feed = FeedSource(
        name="Mistral", url="https://mistral.ai/news/rss.xml", category="lab_rss"
    )
    broken_xml_feed = FeedSource(
        name="ArXiv cs.AI", url="https://rss.arxiv.org/rss/cs.AI", category="arxiv"
    )

    recent_pub = "Tue, 29 Dec 2026 09:00:00 GMT"
    stale_pub = "Sun, 27 Dec 2026 10:00:00 GMT"  # > 36h before NOW
    hn_recent_ts = int((NOW - timedelta(hours=2)).timestamp())

    huge_paragraph = "Transformer inference kernel optimization details. " * 250
    article_html = (
        "<html><head><title>Deep Article</title></head><body>"
        f"<article><p>{huge_paragraph}</p></article></body></html>"
    )

    with respx.mock(assert_all_called=False) as mock_router:
        mock_router.get(good_feed.url).mock(
            return_value=httpx.Response(
                200,
                text=_rss_xml(
                    [
                        (
                            "OpenAI New Reasoning Model",
                            "https://openai.com/news/reasoning/?utm_source=rss",
                            recent_pub,
                            "RSS summary for reasoning model.",
                        ),
                        (
                            "Old Article Outside 36h Window",
                            "https://openai.com/news/old-post",
                            stale_pub,
                            "Should be filtered out.",
                        ),
                    ]
                ),
            )
        )
        mock_router.get(broken_http_feed.url).mock(return_value=httpx.Response(503, text="down"))
        mock_router.get(broken_xml_feed.url).mock(
            return_value=httpx.Response(200, text="<rss><broken>")
        )

        # HackerNews: 1 duplicate of OpenAI URL, 1 unique AI story (times out), 1 non-AI story
        mock_router.get(f"{HN_API_BASE_URL}/topstories.json").mock(
            return_value=httpx.Response(200, json=[101, 102, 103])
        )
        mock_router.get(f"{HN_API_BASE_URL}/item/101.json").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": 101,
                    "type": "story",
                    "title": "OpenAI New Reasoning Model (HN Discussion)",
                    "url": "https://openai.com/news/reasoning?utm_medium=hn&fbclid=123",
                    "time": hn_recent_ts,
                },
            )
        )
        mock_router.get(f"{HN_API_BASE_URL}/item/102.json").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": 102,
                    "type": "story",
                    "title": "New vLLM scheduler cuts LLM latency",
                    "url": "https://vllm.example.org/blog/scheduler",
                    "time": hn_recent_ts - 60,
                },
            )
        )
        mock_router.get(f"{HN_API_BASE_URL}/item/103.json").mock(
            return_value=httpx.Response(
                200,
                json={
                    "id": 103,
                    "type": "story",
                    "title": "Best hiking trails in the Alps",
                    "url": "https://hiking.example.org/alps",
                    "time": hn_recent_ts,
                },
            )
        )

        # Article body fetches: 1 succeeds with huge body, 1 times out cleanly
        mock_router.get("https://openai.com/news/reasoning").mock(
            return_value=httpx.Response(200, text=article_html)
        )
        mock_router.get("https://vllm.example.org/blog/scheduler").mock(
            side_effect=httpx.ReadTimeout("Timed out after 10s")
        )

        collector = SourceCollector(
            rss_feeds=(good_feed, broken_http_feed, broken_xml_feed),
            include_hackernews=True,
            lookback_hours=36,
            max_items=60,
        )
        result = await collector.collect(now=NOW)

    # Broken feeds isolated cleanly without failing collection
    assert set(result.source_errors) == {"Mistral", "ArXiv cs.AI"}

    # Stale article & non-AI HN story dropped; duplicate OpenAI URL deduplicated to 1
    assert result.deduplicated_candidates == 2
    assert len(result.articles) == 2
    assert result.extraction_failures == 1

    by_url = {article.source_url: article for article in result.articles}
    assert set(by_url) == {
        "https://openai.com/news/reasoning",
        "https://vllm.example.org/blog/scheduler",
    }

    extracted_article = by_url["https://openai.com/news/reasoning"]
    assert len(extracted_article.raw_excerpt) <= TRIAGE_EXCERPT_MAX_CHARS
    assert extracted_article.full_text is not None
    assert len(extracted_article.full_text) <= DEEP_DIVE_FULL_TEXT_MAX_CHARS
    assert len(extracted_article.full_text) > len(extracted_article.raw_excerpt)

    timed_out_article = by_url["https://vllm.example.org/blog/scheduler"]
    assert timed_out_article.full_text is None
    assert timed_out_article.raw_excerpt == "New vLLM scheduler cuts LLM latency"


@pytest.mark.asyncio
async def test_collector_enforces_max_items_cap_newest_first() -> None:
    feed = FeedSource(
        name="Hugging Face", url="https://huggingface.co/blog/feed.xml", category="lab_rss"
    )
    entries = []
    for idx in range(5):
        ts = (NOW - timedelta(hours=idx)).strftime("%Y-%m-%dT%H:%M:%SZ")
        entries.append((f"Post {idx}", f"https://huggingface.co/blog/p{idx}", ts, f"Summary {idx}"))

    with respx.mock(assert_all_called=False) as mock_router:
        mock_router.get(feed.url).mock(return_value=httpx.Response(200, text=_atom_xml(entries)))
        for idx in range(5):
            mock_router.get(f"https://huggingface.co/blog/p{idx}").mock(
                return_value=httpx.Response(404, text="not found")
            )

        collector = SourceCollector(
            rss_feeds=(feed,),
            include_hackernews=False,
            max_items=3,
        )
        result = await collector.collect(now=NOW)

    assert len(result.articles) == 3
    assert [a.title for a in result.articles] == ["Post 0", "Post 1", "Post 2"]


def test_collector_init_validation() -> None:
    with pytest.raises(ValueError, match="lookback_hours"):
        SourceCollector(lookback_hours=0)
    with pytest.raises(ValueError, match="max_items"):
        SourceCollector(max_items=0)
    with pytest.raises(ValueError, match="article_timeout_sec"):
        SourceCollector(article_timeout_sec=0)
    with pytest.raises(ValueError, match="max_concurrency"):
        SourceCollector(max_concurrency=0)
    with pytest.raises(ValueError, match="Quota for category"):
        SourceCollector(category_quotas={"arxiv": -1})


def test_apply_category_quotas_prevents_arxiv_starvation_and_round_robins() -> None:
    candidates: list[tuple[str, FeedItemCandidate]] = []

    # 30 cs.AI + 30 cs.CL papers all newer than lab/hn/blog items
    for idx in range(30):
        for src in ("ArXiv cs.AI", "ArXiv cs.CL"):
            slug = "ai" if src.endswith("cs.AI") else "cl"
            url = f"https://arxiv.org/abs/{slug}-{idx}"
            candidates.append(
                (
                    url,
                    FeedItemCandidate(
                        source_name=src,
                        source_url=url,
                        title=f"{src} paper {idx}",
                        published_at=NOW - timedelta(minutes=idx),
                        summary="abstract",
                        feed_category="arxiv",
                    ),
                )
            )

    # Older high-signal items from lab_rss, hn, and blog
    for idx in range(2):
        url = f"https://openai.com/news/p{idx}"
        candidates.append(
            (
                url,
                FeedItemCandidate(
                    source_name="OpenAI",
                    source_url=url,
                    title=f"Lab post {idx}",
                    published_at=NOW - timedelta(hours=10 + idx),
                    summary="lab",
                    feed_category="lab_rss",
                ),
            )
        )
    for idx in range(25):
        url = f"https://hn.example.org/{idx}"
        candidates.append(
            (
                url,
                FeedItemCandidate(
                    source_name="HackerNews",
                    source_url=url,
                    title=f"HN post {idx}",
                    published_at=NOW - timedelta(hours=12, minutes=idx),
                    summary="hn",
                    feed_category="hn",
                ),
            )
        )
    for idx in range(2):
        url = f"https://simonwillison.net/p{idx}"
        candidates.append(
            (
                url,
                FeedItemCandidate(
                    source_name="Simon Willison",
                    source_url=url,
                    title=f"Blog post {idx}",
                    published_at=NOW - timedelta(hours=15 + idx),
                    summary="blog",
                    feed_category="blog",
                ),
            )
        )

    selected = apply_category_quotas(
        candidates,
        max_items=40,
        category_quotas=DEFAULT_CATEGORY_QUOTAS,
    )
    assert len(selected) == 39  # 2 lab + 2 blog + 10 arxiv + 25 hn (backfilled, arxiv capped at 10)

    counts: dict[str, int] = {}
    arxiv_sources: dict[str, int] = {}
    for _, cand in selected:
        counts[cand.feed_category] = counts.get(cand.feed_category, 0) + 1
        if cand.feed_category == "arxiv":
            arxiv_sources[cand.source_name] = arxiv_sources.get(cand.source_name, 0) + 1

    assert counts == {"lab_rss": 2, "blog": 2, "hn": 25, "arxiv": 10}
    assert arxiv_sources == {"ArXiv cs.AI": 5, "ArXiv cs.CL": 5}
