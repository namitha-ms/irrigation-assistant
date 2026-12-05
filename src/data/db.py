"""SQLite connection, schema and transactions.

The only module that opens the database. See the entity-relationship diagram
in the design document, section 7.

Tables:
    farmer(farmer_id PK, name)
    distributary(channel_id PK, capacity_cusecs)
    outlet(outlet_id PK, channel_id FK, flow_cusecs)
    plot(plot_id PK, farmer_id FK, outlet_id FK, area_ha)
    booking(booking_id PK, plot_id FK, outlet_id FK, start_time, end_time,
            status, created_at, updated_at)
    approval_request(request_id PK, plot_id FK, start_time, end_time, reason, status)
    session(session_id PK, farmer_id FK, state_json, messages_json, updated_at)
    audit_log(id PK, session_id FK, ts, tools_json, status, tokens_used)
    setting(key PK, value)

Times are stored as ISO 8601 text, for example 2026-12-09T06:00.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from typing import Iterator


def get_connection() -> sqlite3.Connection:
    """Open a connection to the database file in settings.db_path.

    TODO: use sqlite3.Row as row_factory, turn on foreign keys,
    and open in autocommit mode so transaction() controls BEGIN/COMMIT.
    """
    raise NotImplementedError


def init_db() -> None:
    """Create all tables listed in the module docstring, if they do not exist."""
    raise NotImplementedError


@contextmanager
def transaction() -> Iterator[sqlite3.Connection]:
    """Run a block of writes as one transaction.

    TODO: BEGIN IMMEDIATE (locks the database for writing, so two requests
    cannot take the same slot), COMMIT on success, ROLLBACK on any error.
    """
    raise NotImplementedError
    yield  # pragma: no cover


def get_setting(key: str) -> str:
    """Return a rule value from the setting table, e.g. 'max_booking_hours'."""
    raise NotImplementedError
