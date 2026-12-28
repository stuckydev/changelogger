from __future__ import annotations

import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends

from app.storage.db import get_db

router = APIRouter()


@router.get("/health")
def health(db: Annotated[sqlite3.Connection, Depends(get_db)]):
    db.execute("SELECT 1")
    return {"status": "ok"}
