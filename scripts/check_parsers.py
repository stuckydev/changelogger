"""Minimal parser/finalize self-check. Run: python scripts/check_parsers.py"""

from __future__ import annotations

import asyncio
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.catalog.apps import AppConfig, load_apps
from app.ingestion import pipeline
from app.ingestion.fetcher import draft_from_release
from app.ingestion.normalize import finalize_entry, is_noise_line, normalize_highlights
from app.ingestion.parsers.cachyos_blog import highlights_from_cachyos_html, parse_cachyos_rss
from app.ingestion.parsers.cursor_html import parse_cursor_html
from app.ingestion.parsers.github_releases import extract_body_lines, is_github_noise, parse_github_releases
from app.ingestion.parsers.mtgarena_notes import extract_mtgarena_highlights
from app.ingestion.parsers.rss import parse_rss
from app.ingestion.parsers.todoist_html import parse_todoist_html
from app.ingestion.parsers.zendesk_articles import parse_zendesk_articles
from app.models.changelog import ParsedEntry, StoredEntry
from app.presentation.highlight import highlight_terms
from app.presentation.view_models import build_feed_views, cap_entries_per_app
import app.storage.db as storage_db
from app.storage.entries_repo import count_entries, list_entries
from app.storage.schema import init_schema

GITHUB_RELEASES = [
    {
        "id": 1,
        "tag_name": "v1.2.3",
        "name": "v1.2.3",
        "prerelease": False,
        "draft": False,
        "html_url": "https://github.com/example/repo/releases/tag/v1.2.3",
        "published_at": "2024-06-01T12:00:00Z",
        "body": "- Fixed the thing\n- Added another thing\n",
    },
    {
        "id": 2,
        "tag_name": "v1.2.3-beta.1",
        "name": "Pre-Release v1.2.3-beta.1",
        "prerelease": True,
        "draft": False,
        "html_url": "https://github.com/example/repo/releases/tag/v1.2.3-beta.1",
        "published_at": "2024-06-02T12:00:00Z",
        "body": "prerelease noise",
    },
]

RSS = """<?xml version="1.0"?>
<rss version="2.0">
  <channel>
    <item>
      <title>Stable 1.0</title>
      <link>https://example.com/1.0</link>
      <guid>1.0</guid>
      <pubDate>Sat, 01 Jun 2024 12:00:00 GMT</pubDate>
      <description>&lt;ul&gt;&lt;li&gt;Ship it&lt;/li&gt;&lt;/ul&gt;</description>
    </item>
  </channel>
</rss>
"""

ZENDESK = """{
  "articles": [
    {
      "id": 42,
      "title": "MTG Arena Patch 2024.1",
      "html_url": "https://example.com/article/42",
      "created_at": "2024-06-01T12:00:00Z",
      "body": "<h2>Game Updates</h2><ul><li>Challenge queue fix</li><li>Pre-order booster pack sale</li></ul><h2>Bundles</h2><ul><li>Mastery Pass bundle</li></ul>"
    }
  ]
}"""

CURSOR_HTML = """
<html><body>
<article>
  <h1>Agent layout</h1>
  <span class="label">0.50.5</span>
  <time datetime="2024-06-01T12:00:00Z">Jun 1, 2024</time>
  <a href="/changelog/agent-layout">Changelog</a>
  <ul>
    <li>Fixed the sidebar crash on reload</li>
    <li>Play</li>
  </ul>
</article>
</body></html>
"""

TODOIST_HTML = """
<html><body>
<article>
  <h2>June 1, 2024</h2>
  <h3>New: Quick add</h3>
  <ul>
    <li>📣 Faster quick add</li>
    <li>🐛 Fixed a crash</li>
  </ul>
</article>
</body></html>
"""

OMARCHY_BODY = """
This patch release brings more than a hundred fixes since Omarchy 4.6.1.

You can upgrade existing machines with `Update > Omarchy`.

Install on new machines with the ISO:

- Download: https://iso.omarchy.org/omarchy-4.6.2-x86.iso
- SHA256: `69f49dca35f5a5e2c3d3573b7fc86cfd4dea57ad335cc8ebb3d962a9c037ae90`
- x86_64: https://iso.omarchy.cn/omarchy-cn-4.6.2-x86.iso (`16e21b4dee392159521d6f0795f5c64628f65680d79f824c8b52896d7f3f513a`)

## New hardware

- Support the Microsoft Surface Pro 12th Edition
- Support the Radxa Orion O6 and O6N boards
"""

CACHYOS_RSS = """<?xml version="1.0"?>
<rss version="2.0">
  <channel>
    <item>
      <title>CachyOS November 2026 Release</title>
      <link>https://cachyos.org/blog/2611-november-release/</link>
      <guid>https://cachyos.org/blog/2611-november-release/</guid>
      <pubDate>Sun, 22 Nov 2026 12:19:15 GMT</pubDate>
      <description>Easy Anti-Cheat Support, Recovery Environment, Package Installer Revamp</description>
    </item>
    <item>
      <title>CachyOS Recap 2025 and Merry Christmas</title>
      <link>https://cachyos.org/blog/2025-christmas-new-year/</link>
      <guid>https://cachyos.org/blog/2025-christmas-new-year/</guid>
      <pubDate>Thu, 25 Dec 2025 16:22:43 GMT</pubDate>
      <description>Christmas and new year</description>
    </item>
  </channel>
</rss>
"""

CACHYOS_HTML = """
<html><body>
<article>
  <ul>
    <li>Easy Anti-Cheat:
      <ul>
        <li>Added linux-cachyos-eac, an EAC-compatible kernel variant</li>
        <li>Added eac-setup and eac-status scripts to cachyos-settings</li>
      </ul>
    </li>
    <li>CDN: https://iso.cachyos.org/desktop/261123/cachyos-desktop-linux-261123.iso</li>
    <li>Patreon: https://www.patreon.com/CachyOS</li>
  </ul>
</article>
</body></html>
"""


def _app(**kwargs) -> AppConfig:
    kwargs.setdefault("logo_src", "/static/logos/demo.png")
    return AppConfig(**kwargs)


def _check_github() -> None:
    drafts = [draft for release in GITHUB_RELEASES if (draft := draft_from_release(release))]
    entries = parse_github_releases(drafts, limit=5)
    assert len(entries) == 1, entries
    assert entries[0].title == "v1.2.3"
    assert "Fixed the thing" in entries[0].highlights
    assert draft_from_release(
        {
            "id": 3,
            "tag_name": "v4.6.0-rc2",
            "name": "v4.6.0-rc2",
            "prerelease": True,
            "draft": False,
            "html_url": "https://github.com/omacom/omarchy/releases/tag/v4.6.0-rc2",
            "published_at": "2024-06-03T12:00:00Z",
            "body": "- Release candidate only\n",
        }
    ) is None
    stable = draft_from_release(
        {
            "id": 4,
            "tag_name": "v4.6.1",
            "name": "v4.6.1",
            "prerelease": False,
            "draft": False,
            "html_url": "https://github.com/omacom/omarchy/releases/tag/v4.6.1",
            "published_at": "2024-06-04T12:00:00Z",
            "body": "- Stable fix\n",
        }
    )
    assert stable is not None and stable.tag_name == "v4.6.1"
    store_noise = "Microsoft Store updates can sometimes lag behind"
    assert is_github_noise(store_noise)
    assert not is_noise_line(store_noise)
    wrapped = extract_body_lines(
        "- Bag Space: puts the cheapest item at the far end\n"
        " with the cheapest on the left.\n"
        "- Short fix\n"
        " ![](https://example.com/a.gif)\n"
    )
    assert wrapped == [
        "Bag Space: puts the cheapest item at the far end with the cheapest on the left.",
        "Short fix",
    ]
    omarchy = extract_body_lines(OMARCHY_BODY)
    assert omarchy == [
        "Support the Microsoft Surface Pro 12th Edition",
        "Support the Radxa Orion O6 and O6N boards",
    ]
    assert draft_from_release(
        {
            "id": 5,
            "tag_name": "v4.6.0-rc2",
            "name": "v4.6.0-rc2",
            "prerelease": False,
            "draft": False,
            "html_url": "https://github.com/omacom/omarchy/releases/tag/v4.6.0-rc2",
            "published_at": "2024-06-03T12:00:00Z",
            "body": "- Release candidate only\n",
        }
    ) is None


def _check_rss() -> None:
    entries = parse_rss(RSS, limit=5)
    assert len(entries) == 1
    assert entries[0].highlights == ["Ship it"]


def _check_zendesk() -> None:
    entries = parse_zendesk_articles(
        ZENDESK,
        source_url="https://example.com",
        limit=5,
        extract_highlights=extract_mtgarena_highlights,
    )
    assert len(entries) == 1
    assert entries[0].highlights == ["Challenge queue fix"]


def _check_cursor() -> None:
    entries = parse_cursor_html(CURSOR_HTML, source_url="https://cursor.com/changelog", limit=5)
    assert len(entries) == 1, entries
    assert entries[0].title == "0.50.5 · Agent layout"
    assert entries[0].source_url == "https://cursor.com/changelog/agent-layout"
    assert "Fixed the sidebar crash on reload" in entries[0].highlights
    assert "Play" not in entries[0].highlights


def _check_todoist() -> None:
    entries = parse_todoist_html(TODOIST_HTML, source_url="https://example.com/changelog", limit=5)
    assert len(entries) == 1, entries
    assert entries[0].title == "Quick add"
    assert entries[0].external_id == "2024-06-01"
    assert entries[0].highlights[0] == "📣 Faster quick add"
    assert "🐛 Fixed a crash" in entries[0].highlights


def _check_finalize_owns_normalize() -> None:
    raw = ParsedEntry(
        external_id="1",
        title="  Title  ",
        highlights=[
            "  Fixed the thing  ",
            "view release notes",
            "Fixed the thing",
            "**Search and responsiveness:** Better search",
        ],
        source_url="https://example.com",
        published_at=datetime(2024, 6, 1),
    )
    finalized = finalize_entry(raw, highlight_limit=5)
    assert finalized.title == "Title"
    assert "**" not in finalized.highlights[1]
    assert finalized.highlights == normalize_highlights(
        [
            "  Fixed the thing  ",
            "view release notes",
            "Fixed the thing",
            "**Search and responsiveness:** Better search",
        ]
    )
    assert finalized.highlights[1] == "Search and responsiveness: Better search"


def _check_pipeline() -> None:
    app = _app(
        slug="demo",
        name="Demo",
        source_url="https://example.com",
        parser="rss",
        category="utilities",
    )

    async def _fake_fetch(_app):
        return RSS

    original = pipeline.fetch_source
    pipeline.fetch_source = _fake_fetch
    try:
        entries = asyncio.run(pipeline.parse_recent(app))
    finally:
        pipeline.fetch_source = original
    assert len(entries) == 1
    assert entries[0].highlights == ["Ship it"]


def _check_mtg_view() -> None:
    row = StoredEntry(
        id="row1",
        app_slug="mtgarena",
        title="Friends Challenge update",
        highlights=["Draft queue fix"],
        source_url="https://example.com",
        published_at=datetime(2024, 6, 1),
    )
    app = _app(
        slug="mtgarena",
        name="MTG Arena",
        source_url="https://example.com",
        parser="mtgarena_notes",
        category="games",
        highlight_terms=("Challenge", "Friends", "Draft", "Sealed", "Limited"),
    )
    views = build_feed_views([row], {"mtgarena": app})
    assert len(views) == 1
    html = str(views[0].title_html)
    assert "<mark" not in html
    assert '<span class="feed-card__keyword">Friends</span>' in html
    assert "Challenge" in html
    dirty = highlight_terms("**Search and responsiveness:** Better", ())
    assert str(dirty) == "Search and responsiveness: Better"


def _entry(slug: str, day: int) -> StoredEntry:
    return StoredEntry(
        id=f"{slug}-{day}",
        app_slug=slug,
        title=slug,
        highlights=[],
        source_url="https://example.com",
        published_at=datetime(2026, 10, day),
    )


def _check_feed_cap() -> None:
    apps = {
        "limited": _app(
            slug="limited",
            name="Limited",
            source_url="https://example.com",
            parser="github_releases",
            category="games",
            entries_limit=1,
        ),
        "cursor": _app(
            slug="cursor",
            name="Grok Build",
            source_url="https://example.com",
            parser="cursor_html",
            category="saas",
        ),
    }
    capped = cap_entries_per_app(
        [
            _entry("limited", 24),
            _entry("limited", 23),
            _entry("cursor", 22),
            _entry("cursor", 21),
            _entry("cursor", 20),
        ],
        apps,
    )
    assert [entry.id for entry in capped] == ["limited-24", "cursor-22", "cursor-21"]


def _check_cachyos() -> None:
    entries = parse_cachyos_rss(CACHYOS_RSS, limit=5)
    assert len(entries) == 1, entries
    assert entries[0].title == "CachyOS November 2026 Release"
    assert entries[0].source_url == "https://cachyos.org/blog/2611-november-release/"
    highlights = highlights_from_cachyos_html(CACHYOS_HTML)
    assert highlights == [
        "Added linux-cachyos-eac, an EAC-compatible kernel variant",
        "Added eac-setup and eac-status scripts to cachyos-settings",
    ]


def _check_storage() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        data_dir = Path(tmp)
        storage_db.DATA_DIR = data_dir
        storage_db.DB_PATH = data_dir / "changelogger.db"
        init_schema()
        db = storage_db.connect()
        try:
            db.execute(
                """
                INSERT INTO changelog_entries (
                    id, app_slug, external_id, title, highlights, source_url, published_at, fetched_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "row1",
                    "cursor",
                    "ext1",
                    "Title",
                    '["Ship it"]',
                    "https://example.com",
                    "2024-06-01 12:00:00",
                    "2024-06-01 12:00:00",
                ),
            )
            db.commit()
            entries = list_entries(db, app_slugs=["cursor"], limit=5)
            assert count_entries(db) == 1
            assert len(entries) == 1
            assert entries[0].title == "Title"
            assert entries[0].highlights == ["Ship it"]
            assert list_entries(db, app_slugs=[], limit=5) == []
        finally:
            db.close()


def _check_catalog() -> None:
    apps = {app.slug: app for app in load_apps()}
    assert set(apps) == {
        "todoist",
        "1password",
        "cursor",
        "dockhand",
        "mtgarena",
        "winutil",
        "powertoys",
        "omarchy",
        "cachyos",
    }
    assert apps["mtgarena"].parser == "mtgarena_notes"
    assert apps["cursor"].name == "Grok Build"
    assert apps["cursor"].parser == "cursor_html"
    assert apps["cursor"].source_url == "https://cursor.com/changelog"
    assert apps["todoist"].source_url == "https://www.todoist.com/help/todoist/product-updates/2026-changelog-HD3jJAtLd"
    assert apps["cursor"].entries_limit == 2
    assert apps["dockhand"].parser == "github_releases"
    assert apps["dockhand"].github_repo == "Finsys/dockhand"
    assert apps["dockhand"].source_url == "https://github.com/Finsys/dockhand/releases"
    assert apps["omarchy"].parser == "github_releases"
    assert apps["omarchy"].github_repo == "omacom/omarchy"
    assert apps["omarchy"].source_url == "https://github.com/omacom/omarchy/releases"
    assert apps["cachyos"].parser == "cachyos_blog"
    assert apps["cachyos"].source_url == "https://cachyos.org/rss.xml"
    assert apps["cachyos"].logo_src.endswith("cachyos.webp")


def main() -> None:
    _check_github()
    _check_rss()
    _check_zendesk()
    _check_cursor()
    _check_todoist()
    _check_cachyos()
    _check_finalize_owns_normalize()
    _check_pipeline()
    _check_mtg_view()
    _check_feed_cap()
    _check_storage()
    _check_catalog()
    print("ok")


if __name__ == "__main__":
    main()
