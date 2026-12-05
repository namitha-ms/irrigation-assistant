"""Tests for data/seed.py."""
from data import db
from data.seed import seed


def count(conn, table):
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_seed_inserts_uc1_data(seeded_db):
    with db.connection() as conn:
        plot = conn.execute("SELECT * FROM plot WHERE plot_id = 'P-17'").fetchone()
        assert (plot["farmer_id"], plot["outlet_id"], plot["area_ha"]) == ("F-07", "D2-O3", 4.0)
        assert count(conn, "farmer") == 2
        assert count(conn, "outlet") == 2
    assert db.get_setting("max_booking_hours") == "6"
    assert db.get_setting("quota_rate") == "1.5"


def test_seed_can_run_again_and_clears_bookings(seeded_db):
    with db.transaction() as conn:
        conn.execute("""INSERT INTO booking VALUES ('B-0001', 'P-17', 'D2-O3',
                        '2026-12-09T06:00', '2026-12-09T10:00', 'active', 't', 't')""")
    with db.transaction() as conn:
        seed(conn)
    with db.connection() as conn:
        assert count(conn, "booking") == 0
        assert count(conn, "plot") == 2
