from __future__ import annotations

import sqlite3
from datetime import datetime

from app.models.changelog import ParsedEntry, StoredEntry, highlights_from_json, highlights_to_json, make_entry_id
from app.utils.date_utils import now_utc_naive

LAST_NEW_ENTRIES_KEY = "last_new_entries_count"


def as_datetime(value: datetime | str) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(value)


def dump_datetime(value: datetime) -> str:
    return value.isoformat(sep=" ")


def _to_stored(row: sqlite3.Row) -> StoredEntry:
    return StoredEntry(
        id=row["id"],
        app_slug=row["app_slug"],
        title=row["title"],
        highlights=highlights_from_json(row["highlights"]),
        source_url=row["source_url"],
        published_at=as_datetime(row["published_at"]),
    )


def list_entries(
    db: sqlite3.Connection,
    *,
    app_slugs: list[str] | None = None,
) -> list[StoredEntry]:
    if app_slugs is not None and not app_slugs:
        return []

    sql = """
        SELECT id, app_slug, title, highlights, source_url, published_at
        FROM changelog_entries
    """
    params: list[object] = []
    if app_slugs:
        placeholders = ",".join("?" * len(app_slugs))
        sql += f" WHERE app_slug IN ({placeholders})"
        params.extend(app_slugs)
    sql += " ORDER BY published_at DESC"
    return [_to_stored(row) for row in db.execute(sql, params)]


def count_entries(db: sqlite3.Connection) -> int:
    return db.execute("SELECT COUNT(*) FROM changelog_entries").fetchone()[0]


def latest_sync(db: sqlite3.Connection) -> datetime | None:
    row = db.execute(
        "SELECT fetched_at FROM changelog_entries ORDER BY fetched_at DESC LIMIT 1"
    ).fetchone()
    return as_datetime(row[0]) if row else None


def latest_published_per_app(db: sqlite3.Connection) -> dict[str, datetime]:
    rows = db.execute(
        """
        SELECT app_slug, MAX(published_at)
        FROM changelog_entries
        GROUP BY app_slug
        """
    )
    return {slug: as_datetime(published_at) for slug, published_at in rows}


def sync_errors_by_slug(db: sqlite3.Connection) -> dict[str, str]:
    rows = db.execute(
        "SELECT app_slug, last_error FROM app_sync_status WHERE last_error IS NOT NULL"
    )
    return {row["app_slug"]: row["last_error"] for row in rows if row["last_error"]}


def replace_recent(db: sqlite3.Connection, app_slug: str, entries: list[ParsedEntry]) -> int:
    now = dump_datetime(now_utc_naive())
    previous_ids = {
        row[0]
        for row in db.execute(
            "SELECT external_id FROM changelog_entries WHERE app_slug = ?",
            (app_slug,),
        )
    }
    new_count = sum(1 for entry in entries if entry.external_id not in previous_ids)

    db.execute("DELETE FROM changelog_entries WHERE app_slug = ?", (app_slug,))
    for entry in entries:
        db.execute(
            """
            INSERT INTO changelog_entries (
                id, app_slug, external_id, title, highlights, source_url, published_at, fetched_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                make_entry_id(app_slug, entry.external_id),
                app_slug,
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


def prune_removed_apps(db: sqlite3.Connection, known_slugs: set[str]) -> None:
    if not known_slugs:
        return
    placeholders = ",".join("?" * len(known_slugs))
    params = tuple(known_slugs)
    db.execute(f"DELETE FROM changelog_entries WHERE app_slug NOT IN ({placeholders})", params)
    db.execute(f"DELETE FROM app_sync_status WHERE app_slug NOT IN ({placeholders})", params)


def save_last_new_entries_count(db: sqlite3.Connection, count: int) -> None:
    db.execute(
        """
        INSERT INTO sync_metadata (key, int_value)
        VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET int_value = excluded.int_value
        """,
        (LAST_NEW_ENTRIES_KEY, count),
    )


def get_last_new_entries_count(db: sqlite3.Connection) -> int | None:
    row = db.execute(
        "SELECT int_value FROM sync_metadata WHERE key = ?",
        (LAST_NEW_ENTRIES_KEY,),
    ).fetchone()
    return row[0] if row else None
