from __future__ import annotations

import asyncio
import logging
import re
from datetime import date, datetime
from typing import Literal, assert_never
from urllib.parse import urljoin

import feedparser
from bs4 import BeautifulSoup

from app.catalog.apps import AppConfig
from app.ingestion.errors import FetchError
from app.ingestion.fetcher import fetch_text
from app.models.changelog import ParsedEntry
from app.utils.date_utils import now_display, parse_datetime, parse_datetime_or_now

logger = logging.getLogger(__name__)

# Official sources only. Mixed feeds are filtered to named model launches.
SourceKind = Literal["rss", "anthropic_html", "xai_html", "meta_html", "deepseek_md"]

SOURCES: tuple[tuple[str, SourceKind, str], ...] = (
    ("OpenAI", "rss", "https://openai.com/news/rss.xml"),
    ("Anthropic", "anthropic_html", "https://www.anthropic.com/news/models"),
    ("Google", "rss", "https://deepmind.google/blog/rss.xml"),
    ("xAI", "xai_html", "https://docs.grok.com/developers/release-notes"),
    ("Meta", "meta_html", "https://research.meta.ai/"),
    ("Mistral", "rss", "https://mistral.ai/news/rss"),
    ("DeepSeek", "deepseek_md", "https://api-docs.deepseek.com/updates.md"),
    ("Qwen", "rss", "https://qwen.ai/research/rss"),
    ("Cohere", "rss", "https://docs.cohere.com/changelog.rss"),
    ("Amazon", "rss", "https://aws.amazon.com/blogs/aws/category/artificial-intelligence/amazon-machine-learning/amazon-bedrock/amazon-nova/feed/"),
)

_HYPHEN_RE = re.compile(r"[\u2010-\u2015\u2212]")
_SPACE_RE = re.compile(r"\s+")
_INTRO_RE = re.compile(r"^(?:introducing|announcing|meet)\s+", re.I)
_REJECT_RE = re.compile(
    r"(pricing|price cut|deprecat|retir(?:e|ed|ement)|end of life|"
    r"now available on|available on openrouter|weekly roundup|"
    r"\bhelps\b|\bhelping\b|customer stor|"
    r"available in the eu|for sales|for chile|wallet|"
    r"^redeploying\b)",
    re.I,
)
_MODEL_RE = re.compile(
    r"\b("
    r"gpt-?\d|gpt live|"
    r"claude|opus|sonnet|haiku|fable|mythos|"
    r"gemini|nano banana|genie|lyria|veo|imagen|gemma|"
    r"grok|"
    r"llama|muse|"
    r"mistral|voxtral|codestral|pixtral|ministral|timestral|"
    r"deepseek|"
    r"qwen[\w.-]*|"
    r"command|embed|rerank|parse|transcribe|north|"
    r"nova|"
    r"sora|dall-?e|whisper|images\s+\d"
    r")\b",
    re.I,
)
_PRODUCT_ONLY_RE = re.compile(
    r"\b(chatgpt for|openai for|introducing chatgpt|introducing openai for|"
    r"businesses in chatgpt|intelligent ui|"
    r"grok bot|^grok build$|modalities|"
    r"under the hood|deep dive|raises €|partner|"
    r"bringing specialized|mozilla)\b",
    re.I,
)
_DEEPSEEK_DATE_RE = re.compile(r"^## Date:\s+(\d{4}-\d{2}-\d{2})\s*$")
_DEEPSEEK_HEAD_RE = re.compile(r"^###\s+(.+?)\s*$")
_XAI_DATE_RE = re.compile(
    r"^(January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+(\d{1,2})$"
)
_MONTHS = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}


async def parse(app: AppConfig) -> list[ParsedEntry]:
    results = await asyncio.gather(
        *[_parse_source(provider, kind, url) for provider, kind, url in SOURCES]
    )
    entries: list[ParsedEntry] = []
    for batch in results:
        entries.extend(batch)
    return entries


async def _parse_source(provider: str, kind: SourceKind, url: str) -> list[ParsedEntry]:
    try:
        content = await fetch_text(url)
    except FetchError as exc:
        logger.warning("AI Models fetch failed for %s (%s): %s", provider, url, exc)
        return []
    try:
        return parse_source(provider, kind, content, source_url=url)
    except Exception:
        logger.exception("AI Models parse failed for %s (%s)", provider, url)
        return []


def parse_source(
    provider: str, kind: SourceKind, content: str, *, source_url: str
) -> list[ParsedEntry]:
    match kind:
        case "rss":
            return parse_rss_models(content, provider=provider)
        case "anthropic_html":
            return parse_anthropic_models(content, source_url=source_url)
        case "xai_html":
            return parse_xai_release_notes(content, source_url=source_url)
        case "meta_html":
            return parse_meta_research(content, source_url=source_url)
        case "deepseek_md":
            return parse_deepseek_changelog(content, source_url=source_url)
        case _:
            assert_never(kind)


def parse_rss_models(content: str, *, provider: str) -> list[ParsedEntry]:
    feed = feedparser.parse(content)
    entries: list[ParsedEntry] = []
    for item in feed.entries:
        title = _clean(item.get("title") or "")
        if not title or not is_model_launch(title, provider=provider):
            continue
        link = (item.get("link") or "").strip()
        summary = _plain(item.get("summary") or item.get("description") or "")
        entries.append(
            _entry(
                provider=provider,
                title=title,
                note=summary or title,
                source_url=link or title,
                published_at=parse_datetime_or_now(item.get("published") or item.get("updated")),
                external_id=(item.get("id") or link or title).strip(),
            )
        )
    return entries


def parse_anthropic_models(content: str, *, source_url: str) -> list[ParsedEntry]:
    soup = BeautifulSoup(content, "html.parser")
    entries: list[ParsedEntry] = []
    seen: set[str] = set()
    for row in soup.select("[data-listing-row]"):
        title_el = row.find("h3")
        time_el = row.find("time")
        link_el = row.find("a", href=True)
        if title_el is None or time_el is None or link_el is None:
            continue
        title = _clean(title_el.get_text(" ", strip=True))
        href = urljoin(source_url, link_el["href"])
        if not title or href in seen or not is_model_launch(title, provider="Anthropic"):
            continue
        published = _parse_mdy(time_el.get_text(" ", strip=True))
        if published is None:
            continue
        seen.add(href)
        note_el = row.find("p")
        note = _clean(note_el.get_text(" ", strip=True)) if note_el else title
        entries.append(
            _entry(
                provider="Anthropic",
                title=title,
                note=note,
                source_url=href,
                published_at=published,
                external_id=href,
            )
        )
    return entries


def parse_xai_release_notes(content: str, *, source_url: str) -> list[ParsedEntry]:
    soup = BeautifulSoup(content, "html.parser")
    entries: list[ParsedEntry] = []
    today = now_display().date()
    current_date: datetime | None = None
    for el in soup.find_all(["h2", "h3", "div"]):
        text = _clean(el.get_text(" ", strip=True))
        date_match = _XAI_DATE_RE.fullmatch(text)
        if date_match and el.name == "div":
            month = _MONTHS[date_match.group(1).lower()]
            day = int(date_match.group(2))
            current_date = _yearless_date(month, day, today)
            continue
        if el.name != "h3" or current_date is None:
            continue
        title = text
        if not title or not is_model_launch(title, provider="xAI"):
            continue
        heading_id = (el.get("id") or "").strip()
        link = f"{source_url.rstrip('/')}#{heading_id}" if heading_id else source_url
        note = title
        sibling = el.find_next("p")
        if sibling:
            note = _clean(sibling.get_text(" ", strip=True)) or title
        entries.append(
            _entry(
                provider="xAI",
                title=title,
                note=note,
                source_url=link,
                published_at=current_date,
                external_id=link,
            )
        )
    return entries


def parse_meta_research(content: str, *, source_url: str) -> list[ParsedEntry]:
    soup = BeautifulSoup(content, "html.parser")
    entries: list[ParsedEntry] = []
    seen: set[str] = set()
    for article in soup.find_all("article"):
        link_el = article.find("a", href=re.compile(r"^/blog/"))
        time_el = article.find("time")
        if link_el is None or time_el is None:
            continue
        href = urljoin(source_url, link_el["href"])
        if href in seen:
            continue
        title = _clean(link_el.get("aria-label") or "")
        if title.lower().startswith("read "):
            title = title[5:].strip()
        if not title:
            heading = article.find(["h2", "h3"])
            title = _clean(heading.get_text(" ", strip=True)) if heading else ""
        if not title or not is_model_launch(title, provider="Meta"):
            continue
        published = parse_datetime(time_el.get("datetime") or time_el.get("dateTime"))
        if published is None:
            continue
        seen.add(href)
        desc = article.find("p")
        note = _clean(desc.get_text(" ", strip=True)) if desc else title
        entries.append(
            _entry(
                provider="Meta",
                title=title,
                note=note,
                source_url=href,
                published_at=published,
                external_id=href,
            )
        )
    return entries


def parse_deepseek_changelog(content: str, *, source_url: str) -> list[ParsedEntry]:
    entries: list[ParsedEntry] = []
    current_date: datetime | None = None
    heading: str | None = None
    body: list[str] = []

    def flush() -> None:
        nonlocal heading, body
        if current_date is None or not heading:
            heading = None
            body = []
            return
        if is_model_launch(heading, provider="DeepSeek"):
            note = next((line for line in body if line), heading)
            slug = re.sub(r"[^a-z0-9]+", "-", heading.lower()).strip("-")
            entries.append(
                _entry(
                    provider="DeepSeek",
                    title=heading,
                    note=note,
                    source_url=f"{source_url}#{slug}",
                    published_at=current_date,
                    external_id=f"{current_date.date()}:{heading}",
                )
            )
        heading = None
        body = []

    for raw in content.splitlines():
        line = raw.strip()
        date_match = _DEEPSEEK_DATE_RE.match(line)
        if date_match:
            flush()
            current_date = parse_datetime(date_match.group(1))
            continue
        head_match = _DEEPSEEK_HEAD_RE.match(line)
        if head_match:
            flush()
            heading = _clean(head_match.group(1))
            continue
        if heading and line and not line.startswith("#") and line != "***":
            body.append(_clean(re.sub(r"[*_`]", "", line)))
    flush()
    return entries


def is_model_launch(title: str, *, provider: str) -> bool:
    cleaned = _clean(title)
    if not cleaned or _REJECT_RE.search(cleaned) or _PRODUCT_ONLY_RE.search(cleaned):
        return False
    if provider == "DeepSeek":
        return bool(
            re.search(r"deepseek", cleaned, re.I)
            and re.search(r"\b(release|update)\b", cleaned, re.I)
        )
    if provider == "Cohere":
        return bool(
            re.search(r"\b(announcing|meet)\b", cleaned, re.I) and _MODEL_RE.search(cleaned)
        )
    if provider == "Amazon":
        return bool(
            re.search(r"\b(introducing|announcing)\b.+\bnova\b", cleaned, re.I)
            and not re.search(r"\b(forge|sagemaker|weekly)\b", cleaned, re.I)
        )
    if provider == "Qwen":
        return bool(re.match(r"qwen", cleaned, re.I) and not re.search(r"\bbench\b", cleaned, re.I))
    if provider == "xAI":
        if re.search(
            r"\b(available in the eu|deprecat|retir|end of life|grok bot|modalities|"
            r"enterprise api|tool prices|agent tools)\b",
            cleaned,
            re.I,
        ):
            return False
        if re.fullmatch(r"grok build", cleaned, re.I):
            return False
        return bool(re.search(r"\bgrok\b", cleaned, re.I) and re.search(r"\d", cleaned))
    if provider == "Anthropic":
        return bool(re.search(r"\bclaude\b", cleaned, re.I))
    if provider == "Meta":
        return bool(
            re.search(r"\b(muse|llama)\b", cleaned, re.I)
            and not re.search(r"\bbringing\b", cleaned, re.I)
        )
    if not _MODEL_RE.search(cleaned):
        return False
    if provider == "OpenAI":
        return bool(_INTRO_RE.search(cleaned))
    if provider == "Google":
        if re.search(
            r"\b(is now available|accelerates|helping|for science|computer use|"
            r"agentic video|says hello|lets you)\b",
            cleaned,
            re.I,
        ):
            return False
        return bool(
            _INTRO_RE.search(cleaned)
            or re.match(
                r"(gemini|nano banana|genie|lyria|veo|imagen|gemma)\b",
                cleaned,
                re.I,
            )
        )
    if provider == "Mistral":
        if re.search(
            r"\b(raises|nvidia|discovery|advances|mozilla|humain|studio|physics ai)\b",
            cleaned,
            re.I,
        ):
            return False
        return bool(
            (_INTRO_RE.search(cleaned) and _MODEL_RE.search(cleaned))
            or re.match(
                r"(mistral|voxtral|codestral|pixtral|ministral|timestral)\b.*\d",
                cleaned,
                re.I,
            )
        )
    return bool(_INTRO_RE.search(cleaned))


def _entry(
    *,
    provider: str,
    title: str,
    note: str,
    source_url: str,
    published_at: datetime,
    external_id: str,
) -> ParsedEntry:
    model_name = _model_name(title)
    short_note = note if note and note != title else model_name
    return ParsedEntry(
        external_id=f"{provider}:{external_id}",
        title=model_name,
        highlights=[f"{provider}: {short_note}"],
        source_url=source_url,
        published_at=published_at,
    )


def _model_name(title: str) -> str:
    cleaned = _INTRO_RE.sub("", _clean(title)).strip(" .")
    cleaned = re.sub(r"\s+is(?: now)? available$", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\s+brings\b.*$", "", cleaned, flags=re.I)
    if ":" in cleaned:
        head, _tail = cleaned.split(":", 1)
        if _MODEL_RE.search(head) and len(head) <= 48:
            return head.strip()
    if "," in cleaned:
        head, _tail = cleaned.split(",", 1)
        if _MODEL_RE.search(head) and len(head) <= 56:
            return head.strip()
    return cleaned or title


def _yearless_date(month: int, day: int, today: date) -> datetime | None:
    # shortcut: yearless notes take the latest non-future occurrence; a January date seen later in January next year can still be off by one year
    year = today.year
    try:
        published = datetime(year, month, day)
    except ValueError:
        return None
    if published.date() > today:
        try:
            return datetime(year - 1, month, day)
        except ValueError:
            return None
    return published


def _parse_mdy(value: str) -> datetime | None:
    cleaned = _clean(value)
    for fmt in ("%b %d, %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(cleaned, fmt)
        except ValueError:
            continue
    return parse_datetime(cleaned)


def _clean(text: str) -> str:
    return _SPACE_RE.sub(" ", _HYPHEN_RE.sub("-", text or "")).strip()


def _plain(html: str) -> str:
    if not html:
        return ""
    return _clean(BeautifulSoup(html, "html.parser").get_text(" ", strip=True))
