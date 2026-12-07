"""Tests for data/seed.py."""
from data import db
from data.seed import seed


def count(conn, table):
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_seed_counts(seeded_db):
    with db.connection() as conn:
        assert count(conn, "farmer") == 7
        assert count(conn, "plot") == 10
        assert count(conn, "distributary") == 2
        assert count(conn, "outlet") == 6
        assert count(conn, "booking") == 0
    assert db.get_setting("max_booking_hours") == "6"
    assert db.get_setting("quota_rate") == "1.5"


def test_use_case_plots_are_unchanged(seeded_db):
    with db.connection() as conn:
        plots = {row["plot_id"]: (row["farmer_id"], row["outlet_id"], row["area_ha"])
                 for row in conn.execute("SELECT * FROM plot WHERE plot_id IN ('P-17', 'P-30')")}
        assert plots == {"P-17": ("F-07", "D2-O3", 4.0), "P-30": ("F-12", "D2-O1", 8.0)}
        # F-07 and F-12 have one plot each, so the bot can use it without asking
        assert count(conn, "plot WHERE farmer_id IN ('F-07', 'F-12')") == 2


def test_every_farmer_and_outlet_has_a_plot(seeded_db):
    with db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM farmer WHERE farmer_id NOT IN "
                            "(SELECT farmer_id FROM plot)").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM outlet WHERE outlet_id NOT IN "
                            "(SELECT outlet_id FROM plot)").fetchone()[0] == 0


def test_quotas_are_whole_half_hours(seeded_db):
    with db.connection() as conn:
        for row in conn.execute("SELECT plot_id, area_ha FROM plot"):
            quota = row["area_ha"] * 1.5
            assert quota * 2 == int(quota * 2), row["plot_id"]


def test_capacity_can_be_reached_on_each_channel(seeded_db):
    """All outlets of a distributary running together go over its capacity, so rule R1 can be tested."""
    with db.connection() as conn:
        rows = conn.execute("""SELECT d.channel_id, d.capacity_cusecs, SUM(o.flow_cusecs) AS total
                               FROM distributary d JOIN outlet o ON o.channel_id = d.channel_id
                               GROUP BY d.channel_id""").fetchall()
    assert all(row["total"] > row["capacity_cusecs"] for row in rows)


def test_seed_can_run_again_and_clears_bookings(seeded_db):
    with db.transaction() as conn:
        conn.execute("""INSERT INTO booking VALUES ('B-0001', 'P-17', 'D2-O3',
                        '2026-12-09T06:00', '2026-12-09T10:00', 'active', 't', 't')""")
    with db.transaction() as conn:
        seed(conn)
    with db.connection() as conn:
        assert count(conn, "booking") == 0
        assert count(conn, "plot") == 10
