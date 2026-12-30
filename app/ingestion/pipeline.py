from __future__ import annotations

from typing import assert_never

from app.catalog.apps import AppConfig, ParserType
from app.ingestion.errors import FetchError
from app.ingestion.normalize import finalize_entry
from app.ingestion.parsers import (
    ai_models,
    cachyos_blog,
    cursor_html,
    github_releases,
    mtgarena_notes,
    rss,
    steam_charts,
    todoist_html,
)
from app.models.changelog import ParsedEntry, pick_recent
from app.settings import POWERTOYS_HIGHLIGHT_MAX_CHARS


async def parse_recent(app: AppConfig) -> list[ParsedEntry]:
    try:
        entries = await _parse_source(app)
    except ValueError as exc:
        raise FetchError(str(exc)) from exc

    max_chars = POWERTOYS_HIGHLIGHT_MAX_CHARS if app.slug == "powertoys" else None
    entries = [
        finalize_entry(
            entry,
            highlight_limit=app.highlight_limit,
            highlight_max_chars=max_chars,
        )
        for entry in entries
    ]
    entries = pick_recent(entries, limit=app.entries_limit)
    if not entries:
        raise FetchError("No changelog entry found in source")
    return entries


async def _parse_source(app: AppConfig) -> list[ParsedEntry]:
    parser: ParserType = app.parser
    match parser:
        case "github_releases":
            return await github_releases.parse(app)
        case "rss":
            return await rss.parse(app)
        case "todoist_html":
            return await todoist_html.parse(app)
        case "cursor_html":
            return await cursor_html.parse(app)
        case "mtgarena_notes":
            return await mtgarena_notes.parse(app)
        case "cachyos_blog":
            return await cachyos_blog.parse(app)
        case "ai_models":
            return await ai_models.parse(app)
        case "steam_charts":
            return await steam_charts.parse(app)
        case _:
            assert_never(parser)
