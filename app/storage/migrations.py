from __future__ import annotations

import sqlite3

from app.catalog.apps import load_apps
from app.settings import ENTRIES_PER_APP
from app.storage.db import connect

CHANGELOG_ENTRY_COLUMNS = {
    "id",
    "app_slug",
    "external_id",
    "title",
    "highlights",
    "source_url",
    "published_at",
    "fetched_at",
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS changelog_entries (
    id VARCHAR(64) NOT NULL,
    app_slug VARCHAR(64) NOT NULL,
    external_id VARCHAR(255) NOT NULL,
    title VARCHAR(500) NOT NULL,
    highlights TEXT NOT NULL,
    source_url VARCHAR(1000) NOT NULL,
    published_at DATETIME NOT NULL,
    fetched_at DATETIME NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_entry_app_external UNIQUE (app_slug, external_id)
);
CREATE INDEX IF NOT EXISTS ix_entries_published ON changelog_entries (published_at);
CREATE INDEX IF NOT EXISTS ix_entries_app_published ON changelog_entries (app_slug, published_at);
CREATE TABLE IF NOT EXISTS app_sync_status (
    app_slug VARCHAR(64) NOT NULL,
    last_sync_at DATETIME NOT NULL,
    last_error TEXT,
    PRIMARY KEY (app_slug)
);
CREATE TABLE IF NOT EXISTS sync_metadata (
    key VARCHAR(64) NOT NULL,
    int_value INTEGER NOT NULL,
    PRIMARY KEY (key)
);
"""


def run_migrations() -> None:
    db = connect()
    try:
        _ensure_changelog_entries_schema(db)
        db.executescript(_SCHEMA)
        _trim_app_rows(db)
        db.commit()
    finally:
        db.close()


def _table_names(db: sqlite3.Connection) -> set[str]:
    rows = db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    return {row[0] for row in rows}


def _ensure_changelog_entries_schema(db: sqlite3.Connection) -> None:
    if "changelog_entries" not in _table_names(db):
        return

    columns = {row[1] for row in db.execute("PRAGMA table_info(changelog_entries)")}
    if columns != CHANGELOG_ENTRY_COLUMNS:
        # Personal SQLite cache: schema drift wipes entries; next sync repopulates.
        db.execute("DROP TABLE IF EXISTS changelog_entries")


def _trim_app_rows(db: sqlite3.Connection) -> None:
    if "changelog_entries" not in _table_names(db):
        return

    db.execute(
        """
        DELETE FROM changelog_entries
        WHERE id NOT IN (
            SELECT id FROM (
                SELECT id,
                       ROW_NUMBER() OVER (
                           PARTITION BY app_slug ORDER BY published_at DESC
                       ) AS row_num
                FROM changelog_entries
            ) ranked
            WHERE row_num <= ?
        )
        """,
        (ENTRIES_PER_APP,),
    )
    for app in load_apps():
        if app.entries_limit >= ENTRIES_PER_APP:
            continue
        db.execute(
            """
            DELETE FROM changelog_entries
            WHERE app_slug = ?
              AND id NOT IN (
                SELECT id FROM (
                    SELECT id FROM changelog_entries
                    WHERE app_slug = ?
                    ORDER BY published_at DESC
                    LIMIT ?
                )
              )
            """,
            (app.slug, app.slug, app.entries_limit),
        )
