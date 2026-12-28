from __future__ import annotations

import feedparser
from bs4 import BeautifulSoup

from app.catalog.apps import AppConfig
from app.ingestion.fetcher import fetch_text
from app.models.changelog import ParsedEntry
from app.utils.date_utils import parse_datetime_or_now


async def parse(app: AppConfig) -> list[ParsedEntry]:
    return parse_rss(await fetch_text(app.source_url))


def parse_rss(content: str) -> list[ParsedEntry]:
    feed = feedparser.parse(content)
    if not feed.entries:
        return []

    sorted_items = sorted(
        feed.entries,
        key=lambda entry: parse_datetime_or_now(entry.get("published") or entry.get("updated")),
        reverse=True,
    )
    return [_parse_rss_item(item) for item in sorted_items]


def _parse_rss_item(item) -> ParsedEntry:
    title = (item.get("title") or "Release").strip()
    link = (item.get("link") or "").strip()
    external_id = (item.get("id") or link or title).strip()
    published = parse_datetime_or_now(item.get("published") or item.get("updated"))
    raw_summary = item.get("summary") or item.get("description") or title
    soup = BeautifulSoup(raw_summary, "html.parser")

    raw_lines = [li.get_text(" ", strip=True) for li in soup.find_all("li") if li.get_text(" ", strip=True)]
    if not raw_lines:
        plain = soup.get_text(" ", strip=True)
        raw_lines = [plain] if plain else [title]

    return ParsedEntry(
        external_id=external_id,
        title=title,
        highlights=raw_lines,
        source_url=link or external_id,
        published_at=published,
    )
