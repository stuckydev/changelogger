from __future__ import annotations

import re

import feedparser
from bs4 import BeautifulSoup

from app.ingestion.normalize import is_noise_line
from app.models.changelog import ParsedEntry
from app.settings import ENTRIES_PER_APP
from app.utils.date_utils import parse_datetime_or_now

_RELEASE_TITLE_RE = re.compile(r"\brelease\b", re.I)
_DOWNLOAD_NOISE_RE = re.compile(
    r"(^download\b|^sha-?256\b|\.iso\b|sourceforge\.net|patreon\.com|"
    r"iso\.cachyos\.org|mirror\.cachyos\.org|/ISO/)",
    re.I,
)


def parse_cachyos_rss(content: str, *, limit: int = ENTRIES_PER_APP) -> list[ParsedEntry]:
    feed = feedparser.parse(content)
    items = sorted(
        feed.entries,
        key=lambda entry: parse_datetime_or_now(entry.get("published") or entry.get("updated")),
        reverse=True,
    )
    results: list[ParsedEntry] = []
    for item in items:
        title = (item.get("title") or "").strip()
        if not title or not _RELEASE_TITLE_RE.search(title):
            continue
        link = (item.get("link") or "").strip()
        summary = (item.get("summary") or item.get("description") or title).strip()
        results.append(
            ParsedEntry(
                external_id=(item.get("id") or link or title).strip(),
                title=title,
                highlights=[summary] if summary else [title],
                source_url=link or title,
                published_at=parse_datetime_or_now(item.get("published") or item.get("updated")),
            )
        )
        if len(results) >= limit:
            break
    return results


def highlights_from_cachyos_html(html: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    article = soup.find("article") or soup
    lines: list[str] = []
    for li in article.find_all("li"):
        if li.find("li"):
            continue
        text = re.sub(r"\s+([,.;:)])", r"\1", li.get_text(" ", strip=True))
        text = re.sub(r"([(])\s+", r"\1", text)
        if len(text) < 18 or is_noise_line(text) or _DOWNLOAD_NOISE_RE.search(text):
            continue
        lines.append(text)
    return lines
