from __future__ import annotations

import re

from app.models.changelog import ParsedEntry
from app.settings import HIGHLIGHT_LIMIT, HIGHLIGHT_MAX_CHARS
from app.utils.text import strip_inline_markdown

NOISE_RE = re.compile(
    r"(view release notes|latest versions|see the full release notes|"
    r"learn more about|please note:|read the docs)",
    re.I,
)


def clean_bullet(text: str, *, max_chars: int = HIGHLIGHT_MAX_CHARS) -> str:
    cleaned = re.sub(r"\[\[[!#\w-]+\]\]", "", text)
    cleaned = strip_inline_markdown(cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned.strip(" -•\t"))
    if not cleaned:
        return ""
    if len(cleaned) > max_chars:
        cleaned = cleaned[: max_chars - 1].rsplit(" ", 1)[0] + "…"
    return cleaned


def is_noise_line(text: str) -> bool:
    bullet = clean_bullet(text)
    return not bullet or bool(NOISE_RE.search(bullet))


def normalize_highlights(
    lines: list[str],
    *,
    limit: int = HIGHLIGHT_LIMIT,
    max_chars: int = HIGHLIGHT_MAX_CHARS,
) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()

    for line in lines:
        if is_noise_line(line):
            continue
        bullet = clean_bullet(line, max_chars=max_chars)
        key = bullet.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(bullet)
        if len(result) >= limit:
            break

    return result


def finalize_entry(
    entry: ParsedEntry,
    *,
    highlight_limit: int | None = None,
    highlight_max_chars: int | None = None,
) -> ParsedEntry:
    highlights = normalize_highlights(
        entry.highlights,
        limit=highlight_limit or HIGHLIGHT_LIMIT,
        max_chars=highlight_max_chars or HIGHLIGHT_MAX_CHARS,
    )
    return ParsedEntry(
        external_id=entry.external_id,
        title=strip_inline_markdown(entry.title).strip() or "Latest update",
        highlights=highlights,
        source_url=entry.source_url,
        published_at=entry.published_at,
    )
