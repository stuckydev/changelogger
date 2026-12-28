from __future__ import annotations

import asyncio
import logging
import sqlite3

from app.catalog.apps import AppConfig, load_apps
from app.ingestion.errors import FetchError
from app.ingestion.pipeline import parse_recent
from app.models.changelog import ParsedEntry
from app.storage.entries_repo import (
    prune_removed_apps,
    record_sync_status,
    replace_recent,
    save_last_new_entries_count,
)

logger = logging.getLogger(__name__)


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
        new_count = replace_recent(db, app.slug, outcome)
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
