"""Minimal parser/finalize self-check. Run: python scripts/check_parsers.py"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.catalog.apps import AppConfig, load_apps
from app.ingestion.normalize import finalize_entry, is_noise_line, normalize_highlights
from app.ingestion.parsers import ai_models, cachyos_blog
from app.ingestion.parsers.ai_models import (
    is_model_launch,
    parse_anthropic_models,
    parse_deepseek_changelog,
    parse_rss_models,
    parse_xai_release_notes,
)
from app.ingestion.parsers import rss as rss_parser
from app.ingestion.parsers.cachyos_blog import highlights_from_cachyos_html, parse_cachyos_rss
from app.ingestion.parsers.cursor_html import parse_cursor_html
from app.ingestion.parsers.github_releases import (
    draft_from_release,
    extract_body_lines,
    extract_powertoys_summary,
    is_github_noise,
    parse_github_releases,
    powertoys_entry_from_draft,
)
from app.ingestion.parsers.mtgarena_notes import parse_mtgarena_notes
from app.ingestion.parsers.rss import parse_rss
from app.ingestion.parsers.steam_charts import parse_steam_charts, review_summary_from_html
from app.ingestion.parsers.todoist_html import parse_todoist_html
from app.ingestion.pipeline import parse_recent
from app.models.changelog import ParsedEntry, StoredEntry, pick_recent
from app.presentation.highlight import highlight_terms
from app.presentation.view_models import build_feed_views, format_relative_date
from app.settings import POWERTOYS_HIGHLIGHT_MAX_CHARS
from app.utils.date_utils import DISPLAY_TZ, now_display, now_utc_naive, seconds_until_next_sync
import app.storage.db as storage_db
from app.storage.entries_repo import count_entries, list_entries, replace_recent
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
      <title>CachyOS August 2026 Release</title>
      <link>https://cachyos.org/blog/2608-august-release/</link>
      <guid>https://cachyos.org/blog/2608-august-release/</guid>
      <pubDate>Sun, 09 Aug 2026 17:46:32 GMT</pubDate>
      <description>August release</description>
    </item>
    <item>
      <title>CachyOS June 2026 Release</title>
      <link>https://cachyos.org/blog/2606-june-release/</link>
      <guid>https://cachyos.org/blog/2606-june-release/</guid>
      <pubDate>Sun, 07 Jun 2026 12:00:00 GMT</pubDate>
      <description>June release</description>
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

POWERTOYS_HOTFIX = """
This hotfix release resolves Mouse Without Borders crashes, localized service-account detection, and NTFS junction IPC failures, and disables PowerDisplay refresh-rate control by default. See the [v0.103.3551 release notes](https://github.com/microsoft/PowerToys/releases/tag/v0.103.3551) for the full list of changes in PowerToys v0.103.

## Installer Hashes

| Description | Filename | sha256 hash |
| --- | --- | --- |
| Per user - x64 | PowerToysUserSetup-0.103.3622.0-x64.exe | `F401C5FBE76AD0CAE0245748773B60F38C0018B258909E068B7BAE5064AFE3D8` |

## Highlights

### Mouse Without Borders

- Fixes unhandled COMException crashes in InputInjector during startup.
"""

POWERTOYS_MAJOR = """
Hero image of what's new in version 0.103

## Installer Hashes

| Description | Filename | sha256 hash |
| --- | --- | --- |
| Per user - x64 | PowerToysUserSetup-0.103.3551.0-x64.exe | FA51B2C2760458A2D699C0D80DD3D5024368986C26CDCB00981717F14DED8C60 |

[ptUserX64]: https://github.com/microsoft/PowerToys/releases/download/v0.103.3551/PowerToysUserSetup-0.103.3551.0-x64.exe

##
#### Highlights

For 0.103, we've been heads down on **making PowerToys faster** and **fixing crashes and hangs**, and we updated a lot of our infrastructure along the way. Most of this work happens under the hood, but you should feel it: PowerToys now does less work at startup and runs more reliably day to day.

**⚠️ Important**

- **Microsoft Store users:** If you installed PowerToys through the Microsoft Store, the 0.103 update might not show up yet.
"""

POWERTOYS_NO_SUMMARY = """
## Installer Hashes

| Description | Filename | sha256 hash |
| --- | --- | --- |
| Per user - x64 | setup.exe | abc |

## Highlights

### Command Palette

- Fixed a crash on startup when loading settings.
- Fixed a bug where dock label settings were not persisted.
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
    entries = parse_github_releases(drafts)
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


def _check_powertoys() -> None:
    hotfix = extract_powertoys_summary(POWERTOYS_HOTFIX)
    assert hotfix is not None
    assert hotfix.startswith("This hotfix release resolves Mouse Without Borders crashes")
    assert "COMException" not in hotfix
    major = extract_powertoys_summary(POWERTOYS_MAJOR)
    assert major is not None
    assert major.startswith("For 0.103, we've been heads down")
    assert "Microsoft Store users" not in major
    assert extract_powertoys_summary(POWERTOYS_NO_SUMMARY) is None

    hotfix_draft = draft_from_release(
        {
            "id": 10,
            "tag_name": "v0.103.3622",
            "name": "Release v0.103.3622.0",
            "prerelease": False,
            "draft": False,
            "html_url": "https://github.com/microsoft/PowerToys/releases/tag/v0.103.3622",
            "published_at": "2026-12-29T08:26:51Z",
            "body": POWERTOYS_HOTFIX,
        }
    )
    assert hotfix_draft is not None
    hotfix_entry = finalize_entry(
        powertoys_entry_from_draft(hotfix_draft),
        highlight_max_chars=POWERTOYS_HIGHLIGHT_MAX_CHARS,
    )
    assert hotfix_entry.highlights == [
        "This hotfix release resolves Mouse Without Borders crashes, localized service-account detection, and NTFS junction IPC failures, and disables PowerDisplay refresh-rate control by default. See the v0.103.3551 release notes for the full list of changes in PowerToys v0.103."
    ]

    fallback_draft = draft_from_release(
        {
            "id": 11,
            "tag_name": "v0.0.1",
            "name": "Release v0.0.1",
            "prerelease": False,
            "draft": False,
            "html_url": "https://github.com/microsoft/PowerToys/releases/tag/v0.0.1",
            "published_at": "2026-01-01T00:00:00Z",
            "body": POWERTOYS_NO_SUMMARY,
        }
    )
    assert fallback_draft is not None
    fallback_entry = powertoys_entry_from_draft(fallback_draft)
    assert fallback_entry.highlights == [
        "Fixed a crash on startup when loading settings.",
        "Fixed a bug where dock label settings were not persisted.",
    ]

    generic = parse_github_releases([hotfix_draft])
    assert "Fixes unhandled COMException crashes in InputInjector during startup." in generic[0].highlights


def _check_sync_schedule() -> None:
    zurich = ZoneInfo("Europe/Zurich")
    evening = datetime(2026, 12, 29, 18, 8, tzinfo=zurich)
    assert seconds_until_next_sync(evening) == timedelta(hours=1, minutes=52).total_seconds()
    on_block = datetime(2026, 12, 29, 20, 0, tzinfo=zurich)
    assert seconds_until_next_sync(on_block) == timedelta(hours=4).total_seconds()
    late = datetime(2026, 12, 29, 23, 30, tzinfo=zurich)
    assert seconds_until_next_sync(late) == timedelta(minutes=30).total_seconds()
    assert DISPLAY_TZ.key == "Europe/Zurich"


def _check_rss() -> None:
    entries = parse_rss(RSS)
    assert len(entries) == 1
    assert entries[0].highlights == ["Ship it"]


def _check_zendesk() -> None:
    entries = parse_mtgarena_notes(ZENDESK, source_url="https://example.com")
    assert len(entries) == 1
    assert entries[0].highlights == ["Challenge queue fix"]


def _check_cursor() -> None:
    entries = parse_cursor_html(CURSOR_HTML, source_url="https://cursor.com/changelog")
    assert len(entries) == 1, entries
    assert entries[0].title == "0.50.5 · Agent layout"
    assert entries[0].source_url == "https://cursor.com/changelog/agent-layout"
    assert "Fixed the sidebar crash on reload" in entries[0].highlights
    assert "Play" not in entries[0].highlights


def _check_todoist() -> None:
    entries = parse_todoist_html(TODOIST_HTML, source_url="https://example.com/changelog")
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

    async def _fake_fetch(_url):
        return RSS

    original = rss_parser.fetch_text
    rss_parser.fetch_text = _fake_fetch
    try:
        entries = asyncio.run(parse_recent(app))
    finally:
        rss_parser.fetch_text = original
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


def _parsed(external_id: str, day: int) -> ParsedEntry:
    return ParsedEntry(
        external_id=external_id,
        title=external_id,
        highlights=[],
        source_url="https://example.com",
        published_at=datetime(2026, 10, day),
    )


def _check_pick_recent() -> None:
    picked = pick_recent(
        [
            _parsed("older", 20),
            _parsed("newest", 24),
            _parsed("newest", 23),
            _parsed("middle", 22),
        ],
        limit=2,
    )
    assert [entry.external_id for entry in picked] == ["newest", "middle"]


def _check_cachyos() -> None:
    entries = parse_cachyos_rss(CACHYOS_RSS)
    assert [entry.title for entry in entries] == [
        "CachyOS November 2026 Release",
        "CachyOS August 2026 Release",
        "CachyOS June 2026 Release",
    ]
    assert entries[0].source_url == "https://cachyos.org/blog/2611-november-release/"
    highlights = highlights_from_cachyos_html(CACHYOS_HTML)
    assert highlights == [
        "Added linux-cachyos-eac, an EAC-compatible kernel variant",
        "Added eac-setup and eac-status scripts to cachyos-settings",
    ]

    fetched: list[str] = []

    async def _fake_fetch(url: str) -> str:
        fetched.append(url)
        if url == "https://cachyos.org/rss.xml":
            return CACHYOS_RSS
        return CACHYOS_HTML

    app = _app(
        slug="cachyos",
        name="CachyOS",
        source_url="https://cachyos.org/rss.xml",
        parser="cachyos_blog",
        category="utilities",
        entries_limit=2,
    )
    original = cachyos_blog.fetch_text
    cachyos_blog.fetch_text = _fake_fetch
    try:
        parsed = asyncio.run(cachyos_blog.parse(app))
    finally:
        cachyos_blog.fetch_text = original
    assert [entry.title for entry in parsed] == [
        "CachyOS November 2026 Release",
        "CachyOS August 2026 Release",
    ]
    assert fetched[0] == "https://cachyos.org/rss.xml"
    assert set(fetched[1:]) == {
        "https://cachyos.org/blog/2611-november-release/",
        "https://cachyos.org/blog/2608-august-release/",
    }
    assert parsed[0].highlights == highlights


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
            entries = list_entries(db, app_slugs=["cursor"])
            assert count_entries(db) == 1
            assert len(entries) == 1
            assert entries[0].title == "Title"
            assert entries[0].highlights == ["Ship it"]
            assert list_entries(db, app_slugs=[]) == []
            written = replace_recent(
                db,
                "cursor",
                [
                    ParsedEntry(
                        external_id="ext2",
                        title="Newer",
                        highlights=["Next"],
                        source_url="https://example.com/2",
                        published_at=datetime(2024, 6, 2),
                    )
                ],
            )
            db.commit()
            stored = list_entries(db, app_slugs=["cursor"])
            assert written == 1
            assert len(stored) == 1
            assert stored[0].title == "Newer"
        finally:
            db.close()


AI_MODELS_RSS = """<?xml version="1.0"?>
<rss version="2.0">
  <channel>
    <item>
      <title>Introducing GPT-6.2 Cyber</title>
      <link>https://openai.com/index/introducing-gpt-6-2-cyber</link>
      <guid>gpt-6-2-cyber</guid>
      <pubDate>Mon, 21 Dec 2026 00:00:00 GMT</pubDate>
      <description>Meet GPT-6.2 Cyber, OpenAI's newest cybersecurity model.</description>
    </item>
    <item>
      <title>Introducing ChatGPT for Sales</title>
      <link>https://openai.com/index/chatgpt-sales</link>
      <guid>chatgpt-sales</guid>
      <pubDate>Tue, 17 Nov 2026 17:45:00 GMT</pubDate>
      <description>A sales product, not a model.</description>
    </item>
    <item>
      <title>GPT-Ada helps physicists make progress</title>
      <link>https://openai.com/index/gpt-ada-physics</link>
      <guid>gpt-ada</guid>
      <pubDate>Mon, 21 Dec 2026 06:00:00 GMT</pubDate>
      <description>Customer story.</description>
    </item>
  </channel>
</rss>
"""

ANTHROPIC_HTML = """
<html><body>
<ul>
  <li data-listing-row="1">
    <a href="/claude-opus-5-6-and-sonnet-5-6"><h3>Introducing Claude Opus 5.6 and Claude Sonnet 5.6</h3></a>
    <p>More intelligent models for coding, analysis, and visual work.</p>
    <time>Dec 21, 2026</time>
  </li>
  <li data-listing-row="2">
    <a href="/redeploying-fable-5"><h3>Redeploying Fable 5</h3></a>
    <p>Availability note.</p>
    <time>Jul 1, 2026</time>
  </li>
</ul>
</body></html>
"""

XAI_HTML = """
<html><body>
<div>October 14</div>
<h3 id="grok-voice-30">Grok Voice 3.0 is available</h3>
<p>Speech to Speech.</p>
<div>September 21</div>
<h3 id="grok-47">Grok 4.7</h3>
<p>Frontier model.</p>
<div>September 17</div>
<h3 id="grok-voice-transcribe-20">Grok Voice Transcribe 2.0</h3>
<p>Speech to text.</p>
</body></html>
"""

DEEPSEEK_MD = """# Change Log

## Date: 2026-12-25

### Search API now supports image search

The Search API now supports image search.

## Date: 2026-12-14

### DeepSeek-V4.1-Flash-1214 Update

DeepSeek V4.1 Flash has been updated to DeepSeek-V4.1-Flash-1214.
"""


def _check_ai_models() -> None:
    rss_entries = parse_rss_models(AI_MODELS_RSS, provider="OpenAI")
    assert [entry.title for entry in rss_entries] == ["GPT-6.2 Cyber"]
    assert rss_entries[0].highlights == [
        "OpenAI: Meet GPT-6.2 Cyber, OpenAI's newest cybersecurity model."
    ]
    assert is_model_launch("Introducing ChatGPT for Sales", provider="OpenAI") is False
    assert is_model_launch("GPT-6 models demonstrate intrinsic protein-design capabilities", provider="OpenAI") is False
    assert is_model_launch("Mistral Discovery: Frontier AI in the hands of scientists", provider="Mistral") is False
    assert is_model_launch("Search API now supports image search", provider="DeepSeek") is False
    assert is_model_launch("DeepSeek-V4.1-Flash-1214 Update", provider="DeepSeek") is True

    anthropic = parse_anthropic_models(
        ANTHROPIC_HTML, source_url="https://www.anthropic.com/news/models"
    )
    assert len(anthropic) == 1
    assert anthropic[0].title == "Claude Opus 5.6 and Claude Sonnet 5.6"
    assert anthropic[0].source_url == "https://www.anthropic.com/claude-opus-5-6-and-sonnet-5-6"

    deepseek = parse_deepseek_changelog(
        DEEPSEEK_MD, source_url="https://api-docs.deepseek.com/updates.md"
    )
    assert len(deepseek) == 1
    assert deepseek[0].title == "DeepSeek-V4.1-Flash-1214 Update"
    assert "updated to DeepSeek-V4.1-Flash-1214" in deepseek[0].highlights[0]

    today = now_display().date()
    xai = parse_xai_release_notes(
        XAI_HTML, source_url="https://docs.grok.com/developers/release-notes"
    )
    assert [entry.title for entry in xai] == [
        "Grok Voice 3.0",
        "Grok 4.7",
        "Grok Voice Transcribe 2.0",
    ]
    assert [(entry.published_at.month, entry.published_at.day) for entry in xai] == [
        (10, 14),
        (9, 21),
        (9, 17),
    ]
    for entry in xai:
        assert entry.published_at.date() <= today
        month_day = (entry.published_at.month, entry.published_at.day)
        expected_year = today.year if month_day <= (today.month, today.day) else today.year - 1
        assert entry.published_at.year == expected_year
        assert format_relative_date(entry.published_at) != "heute" or entry.published_at.date() == today

    now = now_utc_naive()
    assert format_relative_date(now) == "heute"
    assert format_relative_date(now + timedelta(days=10)) != "heute"

    fetched: list[str] = []

    async def _fake_fetch(url: str) -> str:
        fetched.append(url)
        if url == "https://openai.com/news/rss.xml":
            return AI_MODELS_RSS
        if url == "https://www.anthropic.com/news/models":
            return ANTHROPIC_HTML
        if url == "https://api-docs.deepseek.com/updates.md":
            return DEEPSEEK_MD
        return "<rss version='2.0'><channel></channel></rss>"

    app = _app(
        slug="ai-models",
        name="AI Models",
        source_url="https://openai.com/news/rss.xml",
        parser="ai_models",
        category="saas",
        entries_limit=3,
    )
    original = ai_models.fetch_text
    ai_models.fetch_text = _fake_fetch
    try:
        parsed = asyncio.run(ai_models.parse(app))
    finally:
        ai_models.fetch_text = original
    titles = {entry.title for entry in parsed}
    assert "GPT-6.2 Cyber" in titles
    assert "Claude Opus 5.6 and Claude Sonnet 5.6" in titles
    assert "DeepSeek-V4.1-Flash-1214 Update" in titles
    assert "ChatGPT for Sales" not in titles
    assert set(fetched) == {url for _provider, _kind, url in ai_models.SOURCES}


def _unix(day: datetime) -> int:
    return int(day.replace(tzinfo=ZoneInfo("UTC")).timestamp())


def _chart_row(
    *,
    rank: int,
    appid: int,
    name: str,
    last_week_rank: int,
    released: datetime | None,
    item_type: int = 0,
    coming_soon: bool = False,
) -> dict:
    release: dict = {}
    if coming_soon:
        release["is_coming_soon"] = True
    elif released is not None:
        release["steam_release_date"] = _unix(released)
    return {
        "rank": rank,
        "appid": appid,
        "last_week_rank": last_week_rank,
        "peak_in_game": 100000,
        "item": {
            "type": item_type,
            "name": name,
            "appid": appid,
            "release": release,
        },
    }


def _check_hitgame() -> None:
    now = datetime(2026, 12, 30)
    payload = {
        "response": {
            "rollup_date": _unix(datetime(2026, 12, 28)),
            "ranks": [
                _chart_row(
                    rank=1,
                    appid=730,
                    name="Counter-Strike 2",
                    last_week_rank=1,
                    released=datetime(2012, 8, 21),
                ),
                _chart_row(
                    rank=5,
                    appid=2694490,
                    name="Path of Exile 2",
                    last_week_rank=5,
                    released=datetime(2026, 12, 11),
                ),
                _chart_row(
                    rank=6,
                    appid=4262460,
                    name="ROB RUN",
                    last_week_rank=6,
                    released=datetime(2026, 11, 4),
                ),
                _chart_row(
                    rank=8,
                    appid=5734740,
                    name="ALL PASSENGERS BUCKLE UP Demo",
                    last_week_rank=-1,
                    released=datetime(2026, 12, 11),
                    item_type=1,
                ),
                _chart_row(
                    rank=9,
                    appid=1,
                    name="Weekend Event Spike",
                    last_week_rank=-1,
                    released=datetime(2024, 1, 1),
                ),
                _chart_row(
                    rank=10,
                    appid=2,
                    name="Unreleased Hit",
                    last_week_rank=-1,
                    released=None,
                    coming_soon=True,
                ),
                _chart_row(
                    rank=11,
                    appid=3,
                    name="Launch Week Hit",
                    last_week_rank=-1,
                    released=datetime(2026, 12, 27),
                ),
            ],
        }
    }
    entries = parse_steam_charts(json.dumps(payload), now=now)
    assert [entry.title for entry in entries] == [
        "Path of Exile 2",
        "ROB RUN",
        "Launch Week Hit",
    ]
    assert entries[0].highlights == ["New popular release (11.12.2026)"]
    assert entries[1].highlights == ["Sustained hype (04.11.2026)"]
    assert entries[2].highlights == ["New popular release (27.12.2026)"]
    assert entries[0].external_id == "2694490"
    assert entries[0].source_url == "https://store.steampowered.com/app/2694490/"
    assert entries[0].published_at == datetime(2026, 12, 28)
    picked = pick_recent(entries, limit=3)
    assert [entry.title for entry in picked] == [
        "Path of Exile 2",
        "ROB RUN",
        "Launch Week Hit",
    ]
    html = """
    <a class="user_reviews_summary_row" data-tooltip-html="77% of the 153,290 user reviews in your language are positive"
       itemprop="aggregateRating">
      <span class="game_review_summary">Mostly Positive</span>
      <span class="responsive_hidden">(153,290)</span>
      <meta content="153290" itemprop="reviewCount"/>
    </a>
    """
    assert review_summary_from_html(html) == "Mostly Positive · 77% (153,290)"
    assert review_summary_from_html("<html></html>") is None
    assert review_summary_from_html(
        '<a itemprop="aggregateRating"><span class="game_review_summary">No user reviews</span></a>'
    ) is None


def _check_catalog() -> None:
    apps = {app.slug: app for app in load_apps()}
    assert set(apps) == {
        "todoist",
        "1password",
        "cursor",
        "dockhand",
        "mtgarena",
        "hitgame",
        "winutil",
        "powertoys",
        "omarchy",
        "cachyos",
        "ai-models",
    }
    assert apps["mtgarena"].parser == "mtgarena_notes"
    assert apps["cursor"].name == "Grok Build"
    assert apps["cursor"].parser == "cursor_html"
    assert apps["cursor"].source_url == "https://cursor.com/changelog"
    assert apps["todoist"].source_url == "https://www.todoist.com/help/todoist/product-updates/2026-changelog-HD3jJAtLd"
    assert apps["cursor"].entries_limit == 2
    assert apps["cursor"].jump_label == "Zum Changelog"
    assert apps["dockhand"].parser == "github_releases"
    assert apps["dockhand"].github_repo == "Finsys/dockhand"
    assert apps["dockhand"].source_url == "https://github.com/Finsys/dockhand/releases"
    assert apps["omarchy"].parser == "github_releases"
    assert apps["omarchy"].github_repo == "omacom/omarchy"
    assert apps["omarchy"].source_url == "https://github.com/omacom/omarchy/releases"
    assert apps["cachyos"].parser == "cachyos_blog"
    assert apps["cachyos"].source_url == "https://cachyos.org/rss.xml"
    assert apps["cachyos"].logo_src.endswith("cachyos.webp")
    assert apps["ai-models"].parser == "ai_models"
    assert apps["ai-models"].name == "AI Models"
    assert apps["ai-models"].entries_limit == 3
    assert apps["ai-models"].jump_label == "Zu den News"
    assert apps["ai-models"].logo_src.endswith("ai-models.webp")
    assert apps["hitgame"].name == "Games"
    assert apps["hitgame"].parser == "steam_charts"
    assert apps["hitgame"].category == "games"
    assert apps["hitgame"].entries_limit == 3
    assert apps["hitgame"].jump_label == "Zum Game"
    assert apps["hitgame"].source_url == "https://store.steampowered.com/charts/mostplayed"


def main() -> None:
    _check_github()
    _check_powertoys()
    _check_sync_schedule()
    _check_rss()
    _check_zendesk()
    _check_cursor()
    _check_todoist()
    _check_cachyos()
    _check_ai_models()
    _check_hitgame()
    _check_finalize_owns_normalize()
    _check_pipeline()
    _check_mtg_view()
    _check_pick_recent()
    _check_storage()
    _check_catalog()
    print("ok")


if __name__ == "__main__":
    main()
