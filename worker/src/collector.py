"""Multi-source AI news collector, URL normalizer & trafilatura extractor (Phase 2, Step 2.3.1).

Ingests candidates from:
- HackerNews API (AI keyword filter)
- Official AI lab RSS feeds (OpenAI, Anthropic, Google DeepMind, Hugging Face, Mistral)
- ArXiv ``cs.AI`` and ``cs.CL`` RSS feeds
- Simon Willison Atom feed

Enforces a 36-hour lookback window, max 60 items, tracking-param URL normalization
and exact deduplication, ``trafilatura`` body extraction with a strict 10-second
per-URL timeout, 3,000-char triage / 8,000-char deep-dive caps, and graceful
per-source failure isolation.
"""

from __future__ import annotations

import asyncio
import html
import re
import xml.etree.ElementTree as ET
from collections import defaultdict, deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
import trafilatura

from src.schemas import FeedCategory, RawArticle

DEFAULT_LOOKBACK_HOURS = 36
DEFAULT_MAX_ITEMS = 60
DEFAULT_ARTICLE_TIMEOUT_SEC = 10.0
DEFAULT_FEED_TIMEOUT_SEC = 15.0
TRIAGE_EXCERPT_MAX_CHARS = 3000
DEEP_DIVE_FULL_TEXT_MAX_CHARS = 8000
DEFAULT_HN_SCAN_LIMIT = 60

DEFAULT_CATEGORY_QUOTAS: dict[FeedCategory, int] = {
    "lab_rss": 20,
    "hn": 20,
    "blog": 10,
    "arxiv": 10,
}

# Backfill priority when total selected items < max_items (arxiv remains strictly capped).
_BACKFILL_PRIORITY: tuple[FeedCategory, ...] = ("lab_rss", "hn", "blog", "other")

HN_API_BASE_URL = "https://hacker-news.firebaseio.com/v0"

_TRACKING_QUERY_KEYS = frozenset(
    {
        "fbclid",
        "gclid",
        "igshid",
        "mc_cid",
        "mc_eid",
        "ref",
        "ref_src",
        "s",
        "si",
        "source",
        "trk",
        "yclid",
    }
)

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"\s+")

AI_KEYWORD_RE = re.compile(
    r"\b("
    r"ai|llm|llms|gpt|gpt-\d+|chatgpt|claude|gemini|mistral|llama|qwen|deepseek|"
    r"openai|anthropic|deepmind|hugging\s*face|huggingface|vllm|mlx|ollama|"
    r"transformer|transformers|diffusion|multimodal|reasoning\s+model|"
    r"quantization|fine-?tuning|rag|agentic|mcp|neural\s+network|"
    r"machine\s+learning|deep\s+learning|reinforcement\s+learning|"
    r"pytorch|jax|cuda|triton|inference|embedding|embeddings|benchmark|"
    r"foundation\s+model|open-?weight|open\s+weights|speech-?to-?text|tts"
    r")\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class FeedSource:
    """Definition of an RSS or Atom news feed."""

    name: str
    url: str
    category: FeedCategory


# Official Anthropic & Mistral RSS URLs return 404; use community-maintained mirrors.
_AI_RSS_MIRROR_BASE = (
    "https://raw.githubusercontent.com/alan-turing-institute/ai-rss-feeds/refs/heads/main/feeds"
)

DEFAULT_RSS_FEEDS: tuple[FeedSource, ...] = (
    FeedSource(name="OpenAI", url="https://openai.com/news/rss.xml", category="lab_rss"),
    FeedSource(
        name="Anthropic News",
        url=f"{_AI_RSS_MIRROR_BASE}/anthropic-news.xml",
        category="lab_rss",
    ),
    FeedSource(
        name="Anthropic Research",
        url=f"{_AI_RSS_MIRROR_BASE}/anthropic-research.xml",
        category="lab_rss",
    ),
    FeedSource(
        name="Google DeepMind",
        url="https://deepmind.google/blog/rss.xml",
        category="lab_rss",
    ),
    FeedSource(
        name="Hugging Face",
        url="https://huggingface.co/blog/feed.xml",
        category="lab_rss",
    ),
    FeedSource(
        name="Mistral",
        url=f"{_AI_RSS_MIRROR_BASE}/mistral-news.xml",
        category="lab_rss",
    ),
    FeedSource(name="ArXiv cs.AI", url="https://rss.arxiv.org/rss/cs.AI", category="arxiv"),
    FeedSource(name="ArXiv cs.CL", url="https://rss.arxiv.org/rss/cs.CL", category="arxiv"),
    FeedSource(
        name="Simon Willison",
        url="https://simonwillison.net/atom/everything/",
        category="blog",
    ),
)


@dataclass(frozen=True)
class FeedItemCandidate:
    """Intermediate normalized feed entry prior to full-body extraction."""

    source_name: str
    source_url: str
    title: str
    published_at: datetime
    summary: str
    feed_category: FeedCategory


@dataclass
class CollectionResult:
    """Output of a collection run including isolated per-source errors."""

    articles: list[RawArticle] = field(default_factory=list)
    source_errors: dict[str, str] = field(default_factory=dict)
    raw_candidates: int = 0
    deduplicated_candidates: int = 0
    extraction_failures: int = 0


def normalize_url(url: str) -> str:
    """Normalize a URL for exact deduplication (strip tracking params & fragments)."""
    stripped = url.strip()
    parts = urlsplit(stripped)
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"} or not parts.netloc:
        raise ValueError(f"Unsupported or invalid HTTP URL: {url!r}")

    hostname = (parts.hostname or "").lower()
    port = parts.port
    is_default_port = (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    netloc = hostname if (port is None or is_default_port) else f"{hostname}:{port}"

    path = parts.path or ""
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")

    filtered_query = [
        (key, val)
        for key, val in parse_qsl(parts.query, keep_blank_values=False)
        if not key.lower().startswith("utm_") and key.lower() not in _TRACKING_QUERY_KEYS
    ]
    filtered_query.sort(key=lambda item: (item[0].lower(), item[1]))
    query = urlencode(filtered_query, doseq=True)

    return urlunsplit((scheme, netloc, path, query, ""))


def clean_plain_text(text: str) -> str:
    """Strip basic HTML tags, unescape entities, and collapse whitespace."""
    unescaped = html.unescape(text)
    without_tags = _HTML_TAG_RE.sub(" ", unescaped)
    return _WHITESPACE_RE.sub(" ", without_tags).strip()


def truncate_text(text: str, max_chars: int) -> str:
    """Truncate text cleanly to at most ``max_chars`` characters."""
    cleaned = text.strip()
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[:max_chars].rstrip()


def is_ai_relevant(title: str) -> bool:
    """Return True if a HackerNews story title matches AI/ML keywords."""
    return bool(AI_KEYWORD_RE.search(title))


def parse_timestamp(raw_value: str | None) -> datetime | None:
    """Parse RFC-2822 or ISO-8601 timestamps into timezone-aware UTC datetimes."""
    if not raw_value or not raw_value.strip():
        return None
    text = raw_value.strip()

    try:
        iso_candidate = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
        dt = datetime.fromisoformat(iso_candidate)
        return dt.astimezone(UTC) if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    except ValueError:
        pass

    try:
        dt = parsedate_to_datetime(text)
        return dt.astimezone(UTC) if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    except (TypeError, ValueError):
        return None


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _child_text(element: ET.Element, *names: str) -> str:
    targets = {name.lower() for name in names}
    for child in element:
        if _local_tag(child.tag) in targets:
            text = "".join(child.itertext()).strip()
            if text:
                return text
    return ""


def _extract_atom_link(entry: ET.Element) -> str:
    fallback = ""
    for child in entry:
        if _local_tag(child.tag) != "link":
            continue
        href = (child.attrib.get("href") or "").strip()
        if not href:
            href = (child.text or "").strip()
        if not href:
            continue
        rel = (child.attrib.get("rel") or "alternate").lower()
        if rel == "alternate":
            return href
        if not fallback:
            fallback = href
    return fallback


def parse_feed_xml(xml_text: str, source: FeedSource) -> list[FeedItemCandidate]:
    """Parse an RSS 2.0 or Atom 1.0 XML feed into normalized candidates."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ValueError(f"Malformed XML from {source.name}: {exc}") from exc

    candidates: list[FeedItemCandidate] = []
    root_tag = _local_tag(root.tag)

    if root_tag == "feed":
        # Atom 1.0
        for child in root:
            if _local_tag(child.tag) != "entry":
                continue
            title = clean_plain_text(_child_text(child, "title"))
            link = _extract_atom_link(child)
            published = parse_timestamp(_child_text(child, "published", "updated"))
            summary = clean_plain_text(_child_text(child, "summary", "content"))
            if not title or not link or published is None:
                continue
            candidates.append(
                FeedItemCandidate(
                    source_name=source.name,
                    source_url=link,
                    title=title,
                    published_at=published,
                    summary=summary or title,
                    feed_category=source.category,
                )
            )
        return candidates

    # RSS 2.0 / RDF
    for element in root.iter():
        if _local_tag(element.tag) != "item":
            continue
        title = clean_plain_text(_child_text(element, "title"))
        link = _child_text(element, "link")
        published = parse_timestamp(_child_text(element, "pubdate", "date", "updated"))
        summary = clean_plain_text(_child_text(element, "description", "encoded", "summary"))
        if not title or not link or published is None:
            continue
        candidates.append(
            FeedItemCandidate(
                source_name=source.name,
                source_url=link,
                title=title,
                published_at=published,
                summary=summary or title,
                feed_category=source.category,
            )
        )
    return candidates


def extract_body_from_html(html_content: str) -> str | None:
    """Extract clean article body text from raw HTML using ``trafilatura``."""
    if not html_content.strip():
        return None
    extracted: object = trafilatura.extract(
        html_content,
        include_comments=False,
        include_tables=False,
        no_fallback=False,
    )
    if not isinstance(extracted, str):
        return None
    cleaned = _WHITESPACE_RE.sub(" ", extracted).strip()
    return cleaned or None


def _order_category_candidates(
    category: FeedCategory,
    items: list[tuple[str, FeedItemCandidate]],
) -> list[tuple[str, FeedItemCandidate]]:
    """Sort candidates newest-first; round-robin distinct feeds inside ``arxiv``."""
    sorted_items = sorted(items, key=lambda pair: pair[1].published_at, reverse=True)
    if category != "arxiv":
        return sorted_items

    by_source: dict[str, deque[tuple[str, FeedItemCandidate]]] = defaultdict(deque)
    for pair in sorted_items:
        by_source[pair[1].source_name].append(pair)

    source_names = sorted(by_source)
    interleaved: list[tuple[str, FeedItemCandidate]] = []
    while any(by_source[name] for name in source_names):
        for name in source_names:
            if by_source[name]:
                interleaved.append(by_source[name].popleft())
    return interleaved


def apply_category_quotas(
    deduped: Sequence[tuple[str, FeedItemCandidate]],
    *,
    max_items: int = DEFAULT_MAX_ITEMS,
    category_quotas: Mapping[FeedCategory, int] = DEFAULT_CATEGORY_QUOTAS,
) -> list[tuple[str, FeedItemCandidate]]:
    """Select up to ``max_items`` candidates using per-category quotas and backfill.

    Prevents high-volume feeds (notably ArXiv daily batches) from crowding out
    official AI lab announcements, HackerNews stories, and blogs. Non-``arxiv``
    categories can backfill unused quota slots newest-first; ``arxiv`` stays
    strictly bounded by its configured quota.
    """
    grouped: dict[FeedCategory, list[tuple[str, FeedItemCandidate]]] = defaultdict(list)
    for pair in deduped:
        grouped[pair[1].feed_category].append(pair)

    ordered_by_cat: dict[FeedCategory, list[tuple[str, FeedItemCandidate]]] = {
        cat: _order_category_candidates(cat, items) for cat, items in grouped.items()
    }

    selected: list[tuple[str, FeedItemCandidate]] = []
    leftovers: dict[FeedCategory, list[tuple[str, FeedItemCandidate]]] = {}

    for cat in ("lab_rss", "hn", "blog", "other", "arxiv"):
        items = ordered_by_cat.get(cat, [])
        if not items:
            continue
        quota = category_quotas.get(cat, max_items)
        if quota < 0:
            raise ValueError(f"Quota for category {cat!r} must be >= 0, got {quota}")
        take = min(quota, max_items - len(selected))
        if take > 0:
            selected.extend(items[:take])
        if len(items) > take:
            leftovers[cat] = items[take:]
        if len(selected) >= max_items:
            break

    # Backfill remaining capacity from non-arxiv categories in priority order
    if len(selected) < max_items:
        for cat in _BACKFILL_PRIORITY:
            extra = leftovers.get(cat, [])
            if not extra:
                continue
            remaining = max_items - len(selected)
            selected.extend(extra[:remaining])
            if len(selected) >= max_items:
                break

    selected.sort(key=lambda pair: pair[1].published_at, reverse=True)
    return selected[:max_items]


class SourceCollector:
    """Async multi-source collector with deduplication and body extraction."""

    def __init__(
        self,
        *,
        rss_feeds: Sequence[FeedSource] = DEFAULT_RSS_FEEDS,
        include_hackernews: bool = True,
        hn_api_base_url: str = HN_API_BASE_URL,
        hn_scan_limit: int = DEFAULT_HN_SCAN_LIMIT,
        lookback_hours: int = DEFAULT_LOOKBACK_HOURS,
        max_items: int = DEFAULT_MAX_ITEMS,
        category_quotas: Mapping[FeedCategory, int] = DEFAULT_CATEGORY_QUOTAS,
        feed_timeout_sec: float = DEFAULT_FEED_TIMEOUT_SEC,
        article_timeout_sec: float = DEFAULT_ARTICLE_TIMEOUT_SEC,
        max_concurrency: int = 8,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if lookback_hours <= 0:
            raise ValueError("lookback_hours must be > 0")
        if max_items <= 0:
            raise ValueError("max_items must be > 0")
        if article_timeout_sec <= 0:
            raise ValueError("article_timeout_sec must be > 0")
        if max_concurrency <= 0:
            raise ValueError("max_concurrency must be > 0")
        for cat, quota in category_quotas.items():
            if quota < 0:
                raise ValueError(f"Quota for category {cat!r} must be >= 0, got {quota}")

        self._rss_feeds = tuple(rss_feeds)
        self._include_hackernews = include_hackernews
        self._hn_api_base_url = hn_api_base_url.rstrip("/")
        self._hn_scan_limit = hn_scan_limit
        self._lookback_hours = lookback_hours
        self._max_items = max_items
        self._category_quotas: dict[FeedCategory, int] = dict(category_quotas)
        self._feed_timeout_sec = feed_timeout_sec
        self._article_timeout_sec = article_timeout_sec
        self._max_concurrency = max_concurrency
        self._external_client = client

    async def _fetch_rss_source(
        self,
        client: httpx.AsyncClient,
        source: FeedSource,
    ) -> list[FeedItemCandidate]:
        resp = await client.get(source.url, timeout=self._feed_timeout_sec)
        resp.raise_for_status()
        return parse_feed_xml(resp.text, source)

    async def _fetch_hackernews(
        self,
        client: httpx.AsyncClient,
    ) -> list[FeedItemCandidate]:
        top_resp = await client.get(
            f"{self._hn_api_base_url}/topstories.json",
            timeout=self._feed_timeout_sec,
        )
        top_resp.raise_for_status()
        story_ids = top_resp.json()
        if not isinstance(story_ids, list):
            raise ValueError("Unexpected HackerNews topstories response format")

        sem = asyncio.Semaphore(self._max_concurrency)

        async def _fetch_item(story_id: object) -> FeedItemCandidate | None:
            if not isinstance(story_id, int):
                return None
            async with sem:
                try:
                    item_resp = await client.get(
                        f"{self._hn_api_base_url}/item/{story_id}.json",
                        timeout=self._article_timeout_sec,
                    )
                    item_resp.raise_for_status()
                    data = item_resp.json()
                except (httpx.HTTPError, ValueError):
                    return None
            if not isinstance(data, dict):
                return None
            if data.get("type") != "story" or data.get("deleted") or data.get("dead"):
                return None
            title = str(data.get("title") or "").strip()
            url = str(data.get("url") or "").strip()
            timestamp = data.get("time")
            if not title or not url or not isinstance(timestamp, int):
                return None
            if not is_ai_relevant(title):
                return None
            return FeedItemCandidate(
                source_name="HackerNews",
                source_url=url,
                title=title,
                published_at=datetime.fromtimestamp(timestamp, tz=UTC),
                summary=title,
                feed_category="hn",
            )

        items = await asyncio.gather(
            *(_fetch_item(sid) for sid in story_ids[: self._hn_scan_limit])
        )
        return [item for item in items if item is not None]

    async def _extract_article_body(
        self,
        client: httpx.AsyncClient,
        url: str,
    ) -> str | None:
        try:
            resp = await client.get(url, timeout=self._article_timeout_sec)
            resp.raise_for_status()
        except httpx.HTTPError:
            return None
        return await asyncio.to_thread(extract_body_from_html, resp.text)

    async def collect(self, *, now: datetime | None = None) -> CollectionResult:
        """Fetch all configured feeds, filter/deduplicate, and extract article bodies."""
        reference_now = (now or datetime.now(UTC)).astimezone(UTC)
        cutoff = reference_now - timedelta(hours=self._lookback_hours)
        result = CollectionResult()

        if self._external_client is not None:
            return await self._collect_with_client(self._external_client, cutoff, result)

        async with httpx.AsyncClient(
            follow_redirects=True,
            headers={"User-Agent": "NightWatchBot/0.1 (+https://github.com/klemkourm/NightWatch)"},
        ) as client:
            return await self._collect_with_client(client, cutoff, result)

    async def _collect_with_client(
        self,
        client: httpx.AsyncClient,
        cutoff: datetime,
        result: CollectionResult,
    ) -> CollectionResult:
        all_candidates: list[FeedItemCandidate] = []

        # 1. Fetch all RSS/Atom feeds with per-source error isolation
        async def _safe_rss(source: FeedSource) -> tuple[str, list[FeedItemCandidate], str | None]:
            try:
                items = await self._fetch_rss_source(client, source)
                return source.name, items, None
            except Exception as exc:  # noqa: BLE001
                return source.name, [], str(exc)

        rss_results = await asyncio.gather(*(_safe_rss(src) for src in self._rss_feeds))
        for name, items, err in rss_results:
            if err is not None:
                result.source_errors[name] = err
            else:
                all_candidates.extend(items)

        # 2. Fetch HackerNews with error isolation
        if self._include_hackernews:
            try:
                all_candidates.extend(await self._fetch_hackernews(client))
            except Exception as exc:  # noqa: BLE001
                result.source_errors["HackerNews"] = str(exc)

        result.raw_candidates = len(all_candidates)

        # 3. Filter to lookback window, normalize URLs, sort newest-first, deduplicate & cap
        recent_valid: list[tuple[str, FeedItemCandidate]] = []
        for candidate in all_candidates:
            if candidate.published_at < cutoff:
                continue
            try:
                norm_url = normalize_url(candidate.source_url)
            except ValueError:
                continue
            recent_valid.append((norm_url, candidate))

        recent_valid.sort(key=lambda pair: pair[1].published_at, reverse=True)

        seen_urls: set[str] = set()
        deduped_all: list[tuple[str, FeedItemCandidate]] = []
        for norm_url, candidate in recent_valid:
            if norm_url in seen_urls:
                continue
            seen_urls.add(norm_url)
            deduped_all.append((norm_url, candidate))

        deduped = apply_category_quotas(
            deduped_all,
            max_items=self._max_items,
            category_quotas=self._category_quotas,
        )

        result.deduplicated_candidates = len(deduped)

        # 4. Extract body text via trafilatura with strict per-URL timeout
        sem = asyncio.Semaphore(self._max_concurrency)

        async def _build_article(
            norm_url: str, candidate: FeedItemCandidate
        ) -> tuple[RawArticle, bool]:
            async with sem:
                extracted = await self._extract_article_body(client, norm_url)
            failed = extracted is None
            body = extracted or candidate.summary or candidate.title
            raw_excerpt = truncate_text(body, TRIAGE_EXCERPT_MAX_CHARS)
            full_text = (
                truncate_text(extracted, DEEP_DIVE_FULL_TEXT_MAX_CHARS)
                if extracted is not None
                else None
            )
            article = RawArticle(
                source_name=candidate.source_name,
                source_url=norm_url,
                title=candidate.title,
                published_at=candidate.published_at,
                raw_excerpt=raw_excerpt,
                full_text=full_text,
                feed_category=candidate.feed_category,
            )
            return article, failed

        built = await asyncio.gather(*(_build_article(url, cand) for url, cand in deduped))
        for article, failed in built:
            result.articles.append(article)
            if failed:
                result.extraction_failures += 1

        return result
