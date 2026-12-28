from __future__ import annotations

import logging
from typing import assert_never

from app.catalog.apps import AppConfig, ParserType
from app.ingestion.errors import FetchError
from app.ingestion.fetcher import GitHubReleaseDraft, draft_from_release, fetch_github_releases, fetch_source, fetch_text
from app.ingestion.normalize import finalize_entry
from app.ingestion.parsers.cachyos_blog import highlights_from_cachyos_html, parse_cachyos_rss
from app.ingestion.parsers.cursor_html import parse_cursor_html
from app.ingestion.parsers.github_releases import parse_github_releases
from app.ingestion.parsers.mtgarena_notes import extract_mtgarena_highlights
from app.ingestion.parsers.rss import parse_rss
from app.ingestion.parsers.todoist_html import parse_todoist_html
from app.ingestion.parsers.zendesk_articles import parse_zendesk_articles
from app.models.changelog import ParsedEntry, pick_recent

logger = logging.getLogger(__name__)


async def parse_recent(app: AppConfig) -> list[ParsedEntry]:
    try:
        entries = await _parse_source(app)
    except ValueError as exc:
        raise FetchError(str(exc)) from exc

    entries = [finalize_entry(entry, highlight_limit=app.highlight_limit) for entry in entries]
    entries = pick_recent(entries, limit=app.entries_limit)
    if not entries:
        raise FetchError("No changelog entry found in source")
    return entries


async def _github_drafts(repo: str) -> list[GitHubReleaseDraft]:
    releases = await fetch_github_releases(repo)
    return [draft for release in releases if (draft := draft_from_release(release))]


async def _parse_source(app: AppConfig) -> list[ParsedEntry]:
    limit = app.entries_limit
    parser: ParserType = app.parser
    match parser:
        case "github_releases":
            repo = app.github_repo
            assert repo is not None
            return parse_github_releases(await _github_drafts(repo), limit=limit)
        case "rss":
            return parse_rss(await fetch_source(app), limit=limit)
        case "todoist_html":
            return parse_todoist_html(
                await fetch_source(app), source_url=app.source_url, limit=limit
            )
        case "cursor_html":
            return parse_cursor_html(
                await fetch_source(app), source_url=app.source_url, limit=limit
            )
        case "mtgarena_notes":
            return parse_zendesk_articles(
                await fetch_source(app),
                source_url=app.source_url,
                limit=limit,
                extract_highlights=extract_mtgarena_highlights,
            )
        case "cachyos_blog":
            return await _parse_cachyos_blog(app, limit)
        case _:
            assert_never(parser)


async def _parse_cachyos_blog(app: AppConfig, limit: int) -> list[ParsedEntry]:
    entries = parse_cachyos_rss(await fetch_source(app), limit=limit)
    results: list[ParsedEntry] = []
    for entry in entries:
        try:
            lines = highlights_from_cachyos_html(await fetch_text(entry.source_url))
        except FetchError:
            logger.warning("CachyOS blog fetch failed for %s (%s)", app.slug, entry.source_url)
            lines = []
        if lines:
            entry.highlights = lines
        results.append(entry)
    return results
