"""Synthetic test data. Run once, or again to reset the demo data.
    python -m data.seed      (from the src/ folder)

Running this clears all tables (including bookings, sessions and the audit
log) and inserts a fresh data set. No bookings are added: each test or demo
scenario creates the bookings it needs.

Data set: 7 farmers, 10 plots, 2 distributaries, 6 outlets.
    - D1 (15 cusecs): D1-O1 10, D1-O2 8. Both together are over capacity.
    - D2 (30 cusecs): D2-O1 to D2-O4, 10 each. Only 3 can run at once.
    - F-07 owns P-17 (4 ha) on D2-O3 and F-12 owns P-30 (8 ha) on D2-O1;
      the use cases and tests are built around these two.
    - Plot areas are whole hectares, so every quota (1.5 h per ha) is a
      multiple of 30 minutes.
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

DISTRIBUTARIES = [            # channel_id, capacity_cusecs
    ("D1", 15.0),
    ("D2", 30.0),
]

OUTLETS = [                   # outlet_id, channel_id, flow_cusecs
    ("D1-O1", "D1", 10.0),
    ("D1-O2", "D1", 8.0),
    ("D2-O1", "D2", 10.0),
    ("D2-O2", "D2", 10.0),
    ("D2-O3", "D2", 10.0),
    ("D2-O4", "D2", 10.0),
]

FARMERS = [                   # farmer_id, name
    ("F-01", "Farmer 01"),
    ("F-02", "Farmer 02"),
    ("F-03", "Farmer 03"),
    ("F-04", "Farmer 04"),
    ("F-05", "Farmer 05"),
    ("F-07", "Farmer 07"),
    ("F-12", "Farmer 12"),
]

PLOTS = [                     # plot_id, farmer_id, outlet_id, area_ha     (quota)
    ("P-01", "F-01", "D1-O1", 2.0),   # 3 h    F-01: two plots on the same outlet
    ("P-02", "F-01", "D1-O1", 3.0),   # 4.5 h
    ("P-03", "F-02", "D2-O2", 5.0),   # 7.5 h  F-02: plots on two distributaries
    ("P-04", "F-02", "D1-O2", 1.0),   # 1.5 h  small plot, quota runs out quickly
    ("P-05", "F-03", "D2-O4", 6.0),   # 9 h
    ("P-06", "F-04", "D1-O2", 2.0),   # 3 h
    ("P-07", "F-04", "D2-O2", 3.0),   # 4.5 h
    ("P-08", "F-05", "D2-O4", 4.0),   # 6 h
    ("P-17", "F-07", "D2-O3", 4.0),   # 6 h    main farmer in the use cases
    ("P-30", "F-12", "D2-O1", 8.0),   # 12 h   used in UC8
]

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
