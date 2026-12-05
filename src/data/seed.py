"""Synthetic test data. Run once, or again to reset the demo data.

    python -m data.seed      (from the src/ folder)

Must include (used by the use cases in D1):
    - 20 farmers, 40 plots, 3 distributaries, 12 outlets
    - F-07 owns P-17 (4 ha) on outlet D2-O3
    - F-12 owns P-30 (8 ha)
    - Distributary capacity 30 cusecs; each outlet draws 10 cusecs
    - Settings: max_booking_hours=6, quota_rate=1.5 (h per ha),
      change_deadline_hours=2, rotation_days=7
All names and IDs are made up. No real personal data.
"""
from __future__ import annotations

import sqlite3


def seed(conn: sqlite3.Connection) -> None:
    """Insert the synthetic farmers, plots, distributaries, outlets and settings."""
    raise NotImplementedError


if __name__ == "__main__":
    # TODO: init_db(), then seed(get_connection())
    raise NotImplementedError
