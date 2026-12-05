"""SQLite connection, schema and transactions. 
The tables are defined in schema.sql 

How to use it from other modules:

    # reads
    with connection() as conn:
        rows = conn.execute("SELECT * FROM plot WHERE farmer_id = ?", (farmer_id,)).fetchall()

    # writes: everything inside the block is saved together, or not at all
    with transaction() as conn:
        conn.execute("INSERT INTO booking (...) VALUES (...)", (...))

Times are stored as ISO 8601 text, for example 2026-12-09T06:00.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from shared.config import load_settings

SCHEMA_PATH = Path(__file__).with_name("schema.sql")

# Seconds to wait for another writer to finish before giving up.
LOCK_TIMEOUT_SECONDS = 10

def get_connection() -> sqlite3.Connection:
    """Open a new connection to the database file in settings.db_path.
    """
    db_path = load_settings().db_path
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, isolation_level=None, timeout=LOCK_TIMEOUT_SECONDS)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn

@contextmanager
def connection() -> Iterator[sqlite3.Connection]:
    """A connection for reads that is always closed afterwards."""
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()

def init_db() -> None:
    """Create the tables and indexes from schema.sql."""
    with connection() as conn:
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))

@contextmanager
def transaction() -> Iterator[sqlite3.Connection]:
    """Run a block of writes as one transaction.

    BEGIN IMMEDIATE takes the write lock at the start, so two requests
    cannot both check a slot and then both book it. The block is committed
    if it finishes normally and rolled back if anything raises an error.
    """
    with connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        else:
            conn.execute("COMMIT")

def get_setting(key: str) -> str:
    """Return a rule value from the setting table, e.g. 'max_booking_hours'."""
    with connection() as conn:
        row = conn.execute("SELECT value FROM setting WHERE key = ?", (key,)).fetchone()
    if row is None:
        raise KeyError(f"Setting '{key}' is missing. Run the seed script: python -m data.seed")
    return row["value"]
