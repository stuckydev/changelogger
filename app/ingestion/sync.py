from __future__ import annotations

import asyncio
import logging
import sqlite3

from app.catalog.apps import AppConfig, load_apps
from app.ingestion.errors import FetchError
from app.ingestion.pipeline import parse_recent
from app.models.changelog import ParsedEntry, highlights_to_json, make_entry_id
from app.storage.entries_repo import dump_datetime, save_last_new_entries_count
from app.utils.date_utils import now_utc_naive

logger = logging.getLogger(__name__)


def replace_recent(db: sqlite3.Connection, app: AppConfig, entries: list[ParsedEntry]) -> int:
    now = dump_datetime(now_utc_naive())
    previous_ids = {
        row[0]
        for row in db.execute(
            "SELECT external_id FROM changelog_entries WHERE app_slug = ?",
            (app.slug,),
        )
    }
    new_count = sum(1 for entry in entries if entry.external_id not in previous_ids)

    db.execute("DELETE FROM changelog_entries WHERE app_slug = ?", (app.slug,))
    for entry in entries:
        db.execute(
            """
            INSERT INTO changelog_entries (
                id, app_slug, external_id, title, highlights, source_url, published_at, fetched_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                make_entry_id(app.slug, entry.external_id),
                app.slug,
                entry.external_id,
                entry.title,
                highlights_to_json(entry.highlights),
                entry.source_url,
                dump_datetime(entry.published_at),
                now,
            ),
        )
    return new_count


def record_sync_status(db: sqlite3.Connection, app_slug: str, error: str | None) -> None:
    db.execute(
        """
        INSERT INTO app_sync_status (app_slug, last_sync_at, last_error)
        VALUES (?, ?, ?)
        ON CONFLICT(app_slug) DO UPDATE SET
            last_sync_at = excluded.last_sync_at,
            last_error = excluded.last_error
        """,
        (app_slug, dump_datetime(now_utc_naive()), error),
    )


def _persist_app_sync(
    db: sqlite3.Connection,
    app: AppConfig,
    outcome: list[ParsedEntry] | FetchError,
) -> tuple[str | None, int]:
    if isinstance(outcome, FetchError):
        record_sync_status(db, app.slug, str(outcome))
        db.commit()
        return str(outcome), 0

    try:
        new_count = replace_recent(db, app, outcome)
        record_sync_status(db, app.slug, None)
        db.commit()
        logger.info("Synced %s: %s", app.slug, outcome[0].title)
        return None, new_count
    except Exception as exc:
        db.rollback()
        logger.exception("Replace failed for %s: %s", app.slug, exc)
        message = str(exc)
        record_sync_status(db, app.slug, message)
        db.commit()
        return message, 0


async def _fetch_entries(app: AppConfig) -> tuple[AppConfig, list[ParsedEntry] | FetchError]:
    try:
        return app, await parse_recent(app)
    except FetchError as exc:
        return app, exc
    except Exception as exc:
        logger.exception("Sync failed for %s: %s", app.slug, exc)
        return app, FetchError(str(exc))


def prune_removed_apps(db: sqlite3.Connection, known_slugs: set[str]) -> None:
    if not known_slugs:
        return
    placeholders = ",".join("?" * len(known_slugs))
    params = tuple(known_slugs)
    db.execute(f"DELETE FROM changelog_entries WHERE app_slug NOT IN ({placeholders})", params)
    db.execute(f"DELETE FROM app_sync_status WHERE app_slug NOT IN ({placeholders})", params)


async def sync_all(db: sqlite3.Connection) -> dict[str, str | None]:
    apps = load_apps()
    known_slugs = {app.slug for app in apps}
    prune_removed_apps(db, known_slugs)
    db.commit()
    outcomes = await asyncio.gather(*[_fetch_entries(app) for app in apps])

    results: dict[str, str | None] = {}
    new_entries_count = 0
    for app, outcome in outcomes:
        try:
            error, new_count = _persist_app_sync(db, app, outcome)
            results[app.slug] = error
            new_entries_count += new_count
        except Exception:
            db.rollback()
            logger.exception("Could not persist sync status for %s", app.slug)
            results[app.slug] = "Could not persist sync status"

    save_last_new_entries_count(db, new_entries_count)
    db.commit()
    return results
