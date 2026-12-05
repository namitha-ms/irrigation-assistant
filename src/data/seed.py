"""Synthetic test data. Run once, or again to reset the demo data.
    python -m data.seed      (from the src/ folder)

Running this clears all tables (including bookings, sessions and the audit
log) and inserts a fresh data set.

Current data:
    - settings: max_booking_hours=6, quota_rate=1.5 (h per ha),
      change_deadline_hours=2, rotation_days=7
    - distributary D2 (30 cusecs) with outlets D2-O1 and D2-O3 (10 cusecs each)
    - F-07 owns P-17 (4 ha) on D2-O3; F-12 owns P-30 (8 ha) on D2-O1

TODO (full data set): 20 farmers, 40 plots, 3 distributaries, 12 outlets.
"""
from __future__ import annotations

import sqlite3

from data.db import init_db, transaction

SETTINGS = {
    "max_booking_hours": "6",
    "quota_rate": "1.5",          # hours per hectare per rotation
    "change_deadline_hours": "2",
    "rotation_days": "7",
}

DISTRIBUTARIES = [("D2", 30.0)]                                  # channel_id, capacity_cusecs
OUTLETS = [("D2-O1", "D2", 10.0), ("D2-O3", "D2", 10.0)]          # outlet_id, channel_id, flow_cusecs
FARMERS = [("F-07", "Farmer 07"), ("F-12", "Farmer 12")]
PLOTS = [("P-17", "F-07", "D2-O3", 4.0), ("P-30", "F-12", "D2-O1", 8.0)]  # plot_id, farmer_id, outlet_id, area_ha

TABLES_IN_DELETE_ORDER = [
    "audit_log", "session", "approval_request", "booking",
    "plot", "outlet", "distributary", "farmer", "setting",
]

def seed(conn: sqlite3.Connection) -> None:
    """Clear all tables and insert the synthetic data. Run inside a transaction."""
    for table in TABLES_IN_DELETE_ORDER:
        conn.execute(f"DELETE FROM {table}")

    conn.executemany("INSERT INTO setting (key, value) VALUES (?, ?)", SETTINGS.items())
    conn.executemany("INSERT INTO distributary (channel_id, capacity_cusecs) VALUES (?, ?)", DISTRIBUTARIES)
    conn.executemany("INSERT INTO outlet (outlet_id, channel_id, flow_cusecs) VALUES (?, ?, ?)", OUTLETS)
    conn.executemany("INSERT INTO farmer (farmer_id, name) VALUES (?, ?)", FARMERS)
    conn.executemany("INSERT INTO plot (plot_id, farmer_id, outlet_id, area_ha) VALUES (?, ?, ?, ?)", PLOTS)


def main() -> None:
    init_db()
    with transaction() as conn:
        seed(conn)
        counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                  for t in reversed(TABLES_IN_DELETE_ORDER)}
    print("Database seeded:")
    for table, n in counts.items():
        print(f"  {table:<17} {n}")


if __name__ == "__main__":
    main()
