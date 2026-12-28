from __future__ import annotations

import sqlite3
from collections.abc import Generator

from app.settings import DATA_DIR, DB_PATH


def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH.as_posix(), check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA foreign_keys=ON")
    return db


def get_db() -> Generator[sqlite3.Connection, None, None]:
    db = connect()
    try:
        yield db
    finally:
        db.close()
