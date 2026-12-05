"""Data access functions. All SQL used by other modules lives here.

Every function takes an optional `conn` keyword argument:

    plots = list_plots_for_farmer("F-07")          # no conn: opens and closes its own

    with transaction() as conn:                    # inside a booking transaction:
        clashes = list_active_bookings_for_outlet(outlet_id, start, end, conn=conn)
        if not clashes:
            booking = insert_booking(plot_id, outlet_id, start, end, conn=conn)

Without `conn`, reads use their own connection and writes run in their own
short transaction. Pass `conn` when several calls must happen under one lock,
for example the rule checks and the insert when making a booking.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterator
from zoneinfo import ZoneInfo

from data.db import connection, transaction
from shared.models import ApprovalRequest, Booking

TIME_FORMAT = "%Y-%m-%dT%H:%M"
LOCAL_TZ = ZoneInfo("Asia/Kolkata")   # all canal times are local Indian time

Conn = sqlite3.Connection | None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

@contextmanager
def _reading(conn: Conn) -> Iterator[sqlite3.Connection]:
    """Use the caller's connection, or open a read connection for this call."""
    if conn is not None:
        yield conn
    else:
        with connection() as own:
            yield own


@contextmanager
def _writing(conn: Conn) -> Iterator[sqlite3.Connection]:
    """Use the caller's connection, or run this call in its own transaction."""
    if conn is not None:
        yield conn
    else:
        with transaction() as own:
            yield own


def to_db_time(dt: datetime) -> str:
    """datetime -> '2026-12-09T06:00'. Seconds and time zone are dropped."""
    return dt.strftime(TIME_FORMAT)


def from_db_time(text: str) -> datetime:
    """'2026-12-09T06:00' -> datetime (no time zone, local canal time)."""
    return datetime.strptime(text, TIME_FORMAT)


def _timestamp() -> str:
    """Current local time, for created_at / updated_at / ts columns."""
    return to_db_time(datetime.now(LOCAL_TZ))


def _next_id(conn: sqlite3.Connection, table: str, column: str, prefix: str) -> str:
    """Next ID for a table: highest existing number + 1, e.g. 'B-0143'.
    Must run in the same transaction as the insert that uses it."""
    row = conn.execute(
        f"""SELECT COALESCE(MAX(CAST(SUBSTR({column}, ?) AS INTEGER)), 0) + 1 AS n
            FROM {table} WHERE {column} LIKE ?""",
        (len(prefix) + 2, f"{prefix}-%"),
    ).fetchone()
    return f"{prefix}-{row['n']:04d}"


def _row_to_booking(row: sqlite3.Row) -> Booking:
    return Booking(
        booking_id=row["booking_id"],
        plot_id=row["plot_id"],
        outlet_id=row["outlet_id"],
        start=from_db_time(row["start_time"]),
        end=from_db_time(row["end_time"]),
        status=row["status"],
    )


def _row_to_request(row: sqlite3.Row) -> ApprovalRequest:
    return ApprovalRequest(
        request_id=row["request_id"],
        plot_id=row["plot_id"],
        start=from_db_time(row["start_time"]),
        end=from_db_time(row["end_time"]),
        reason=row["reason"] or "",
        status=row["status"],
    )


# ---------------------------------------------------------------------------
# Canal setup
# ---------------------------------------------------------------------------

def get_settings(*, conn: Conn = None) -> dict[str, str]:
    """All rule values as a dict, e.g. {'max_booking_hours': '6', ...}."""
    with _reading(conn) as c:
        return {r["key"]: r["value"] for r in c.execute("SELECT key, value FROM setting")}


def get_farmer(farmer_id: str, *, conn: Conn = None) -> dict[str, Any] | None:
    with _reading(conn) as c:
        row = c.execute("SELECT farmer_id, name FROM farmer WHERE farmer_id = ?", (farmer_id,)).fetchone()
    return dict(row) if row else None


_PLOT_SELECT = """
    SELECT p.plot_id, p.farmer_id, p.outlet_id, p.area_ha,
           o.channel_id, o.flow_cusecs, d.capacity_cusecs
    FROM plot p
    JOIN outlet o ON o.outlet_id = p.outlet_id
    JOIN distributary d ON d.channel_id = o.channel_id
"""


def get_plot(plot_id: str, *, conn: Conn = None) -> dict[str, Any] | None:
    """Plot with its outlet and distributary details, or None if unknown."""
    with _reading(conn) as c:
        row = c.execute(_PLOT_SELECT + " WHERE p.plot_id = ?", (plot_id,)).fetchone()
    return dict(row) if row else None


def list_plots_for_farmer(farmer_id: str, *, conn: Conn = None) -> list[dict[str, Any]]:
    with _reading(conn) as c:
        rows = c.execute(_PLOT_SELECT + " WHERE p.farmer_id = ? ORDER BY p.plot_id", (farmer_id,)).fetchall()
    return [dict(r) for r in rows]


def get_outlet(outlet_id: str, *, conn: Conn = None) -> dict[str, Any] | None:
    """Outlet with its distributary capacity, or None if unknown."""
    with _reading(conn) as c:
        row = c.execute(
            """SELECT o.outlet_id, o.channel_id, o.flow_cusecs, d.capacity_cusecs
               FROM outlet o JOIN distributary d ON d.channel_id = o.channel_id
               WHERE o.outlet_id = ?""",
            (outlet_id,),
        ).fetchone()
    return dict(row) if row else None


# ---------------------------------------------------------------------------
# Bookings: reads
# ---------------------------------------------------------------------------
# "Overlapping" means the booking starts before `end` and ends after `start`,
# so back-to-back bookings (one ends at 10:00, the next starts at 10:00) do not overlap.

def get_booking(booking_id: str, *, conn: Conn = None) -> Booking | None:
    with _reading(conn) as c:
        row = c.execute("SELECT * FROM booking WHERE booking_id = ?", (booking_id,)).fetchone()
    return _row_to_booking(row) if row else None


def list_active_bookings_for_outlet(outlet_id: str, start: datetime, end: datetime,
                                    exclude_id: str | None = None, *, conn: Conn = None) -> list[Booking]:
    """Active bookings on one outlet that overlap [start, end)."""
    with _reading(conn) as c:
        rows = c.execute(
            """SELECT * FROM booking
               WHERE status = 'active' AND outlet_id = ?
                 AND start_time < ? AND end_time > ?
                 AND booking_id IS NOT ?
               ORDER BY start_time""",
            (outlet_id, to_db_time(end), to_db_time(start), exclude_id),
        ).fetchall()
    return [_row_to_booking(r) for r in rows]


def list_active_bookings_for_plot(plot_id: str, start: datetime, end: datetime,
                                  exclude_id: str | None = None, *, conn: Conn = None) -> list[Booking]:
    """Active bookings for one plot that overlap [start, end)."""
    with _reading(conn) as c:
        rows = c.execute(
            """SELECT * FROM booking
               WHERE status = 'active' AND plot_id = ?
                 AND start_time < ? AND end_time > ?
                 AND booking_id IS NOT ?
               ORDER BY start_time""",
            (plot_id, to_db_time(end), to_db_time(start), exclude_id),
        ).fetchall()
    return [_row_to_booking(r) for r in rows]


def list_active_bookings_on_channel(channel_id: str, start: datetime, end: datetime,
                                    exclude_id: str | None = None, *, conn: Conn = None
                                    ) -> list[tuple[Booking, float]]:
    """Active bookings on any outlet of a distributary that overlap [start, end),
    each with the flow of its outlet."""
    with _reading(conn) as c:
        rows = c.execute(
            """SELECT b.*, o.flow_cusecs FROM booking b
               JOIN outlet o ON o.outlet_id = b.outlet_id
               WHERE b.status = 'active' AND o.channel_id = ?
                 AND b.start_time < ? AND b.end_time > ?
                 AND b.booking_id IS NOT ?
               ORDER BY b.start_time""",
            (channel_id, to_db_time(end), to_db_time(start), exclude_id),
        ).fetchall()
    return [(_row_to_booking(r), r["flow_cusecs"]) for r in rows]


def list_bookings_for_farmer(farmer_id: str, start: datetime | None = None, end: datetime | None = None,
                             include_cancelled: bool = False, *, conn: Conn = None) -> list[Booking]:
    """The farmer's bookings, optionally limited to those overlapping [start, end)."""
    sql = """SELECT b.* FROM booking b JOIN plot p ON p.plot_id = b.plot_id
             WHERE p.farmer_id = ?"""
    params: list[Any] = [farmer_id]
    if not include_cancelled:
        sql += " AND b.status = 'active'"
    if start is not None:
        sql += " AND b.end_time > ?"
        params.append(to_db_time(start))
    if end is not None:
        sql += " AND b.start_time < ?"
        params.append(to_db_time(end))
    sql += " ORDER BY b.start_time"
    with _reading(conn) as c:
        rows = c.execute(sql, params).fetchall()
    return [_row_to_booking(r) for r in rows]


def hours_booked(plot_id: str, start: datetime, end: datetime,
                 exclude_id: str | None = None, *, conn: Conn = None) -> float:
    """Total hours of the plot's active bookings that start in [start, end)."""
    with _reading(conn) as c:
        row = c.execute(
            """SELECT COALESCE(SUM((julianday(end_time) - julianday(start_time)) * 24), 0) AS hours
               FROM booking
               WHERE status = 'active' AND plot_id = ?
                 AND start_time >= ? AND start_time < ?
                 AND booking_id IS NOT ?""",
            (plot_id, to_db_time(start), to_db_time(end), exclude_id),
        ).fetchone()
    return round(row["hours"], 2)


# ---------------------------------------------------------------------------
# Bookings: writes
# ---------------------------------------------------------------------------
# For bookings, pass the conn of the transaction that checked the rules,
# so the checks and the write happen under one lock.

def insert_booking(plot_id: str, outlet_id: str, start: datetime, end: datetime,
                   *, conn: Conn = None) -> Booking:
    """Create an active booking with the next booking ID (e.g. B-0143) and return it."""
    now = _timestamp()
    with _writing(conn) as c:
        booking_id = _next_id(c, "booking", "booking_id", "B")
        c.execute(
            """INSERT INTO booking (booking_id, plot_id, outlet_id, start_time, end_time,
                                    status, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, 'active', ?, ?)""",
            (booking_id, plot_id, outlet_id, to_db_time(start), to_db_time(end), now, now),
        )
    return Booking(booking_id, plot_id, outlet_id, start, end, "active")


def update_booking_times(booking_id: str, start: datetime, end: datetime, *, conn: Conn = None) -> None:
    with _writing(conn) as c:
        c.execute(
            "UPDATE booking SET start_time = ?, end_time = ?, updated_at = ? WHERE booking_id = ?",
            (to_db_time(start), to_db_time(end), _timestamp(), booking_id),
        )


def set_booking_status(booking_id: str, status: str, *, conn: Conn = None) -> None:
    with _writing(conn) as c:
        c.execute(
            "UPDATE booking SET status = ?, updated_at = ? WHERE booking_id = ?",
            (status, _timestamp(), booking_id),
        )


# ---------------------------------------------------------------------------
# Approval requests
# ---------------------------------------------------------------------------

def insert_approval_request(plot_id: str, start: datetime, end: datetime, reason: str,
                            *, conn: Conn = None) -> ApprovalRequest:
    """Record a pending request with the next request ID (e.g. R-0031) and return it."""
    with _writing(conn) as c:
        request_id = _next_id(c, "approval_request", "request_id", "R")
        c.execute(
            """INSERT INTO approval_request (request_id, plot_id, start_time, end_time,
                                             reason, status, created_at)
               VALUES (?, ?, ?, ?, ?, 'pending', ?)""",
            (request_id, plot_id, to_db_time(start), to_db_time(end), reason, _timestamp()),
        )
    return ApprovalRequest(request_id, plot_id, start, end, reason, "pending")


def list_pending_approvals(*, conn: Conn = None) -> list[ApprovalRequest]:
    with _reading(conn) as c:
        rows = c.execute(
            "SELECT * FROM approval_request WHERE status = 'pending' ORDER BY created_at, request_id"
        ).fetchall()
    return [_row_to_request(r) for r in rows]


# ---------------------------------------------------------------------------
# Sessions and audit log
# ---------------------------------------------------------------------------

def load_session(session_id: str, *, conn: Conn = None) -> dict[str, Any] | None:
    """Raw session row: farmer_id, state_json, messages_json (or None if new)."""
    with _reading(conn) as c:
        row = c.execute(
            "SELECT farmer_id, state_json, messages_json FROM session WHERE session_id = ?",
            (session_id,),
        ).fetchone()
    return dict(row) if row else None


def save_session(session_id: str, farmer_id: str | None, state_json: str, messages_json: str,
                 *, conn: Conn = None) -> None:
    """Insert the session, or update it if it already exists."""
    with _writing(conn) as c:
        c.execute(
            """INSERT INTO session (session_id, farmer_id, state_json, messages_json, updated_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT (session_id) DO UPDATE SET
                   farmer_id = excluded.farmer_id,
                   state_json = excluded.state_json,
                   messages_json = excluded.messages_json,
                   updated_at = excluded.updated_at""",
            (session_id, farmer_id, state_json, messages_json, _timestamp()),
        )


def insert_audit_row(session_id: str | None, tools_json: str, status: str | None,
                     tokens_used: int, *, conn: Conn = None) -> None:
    """One row per turn. The caller masks personal details first."""
    with _writing(conn) as c:
        c.execute(
            "INSERT INTO audit_log (session_id, ts, tools_json, status, tokens_used) VALUES (?, ?, ?, ?, ?)",
            (session_id, _timestamp(), tools_json, status, tokens_used),
        )
