"""Tests for data/db.py. Each test uses its own temporary database file."""
import sqlite3

import pytest

from data import db

EXPECTED_TABLES = {
    "farmer", "distributary", "outlet", "plot", "setting",
    "booking", "approval_request", "session", "audit_log",
}


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    """Point DB_PATH at a fresh file and create the tables."""
    path = tmp_path / "test.db"
    monkeypatch.setenv("DB_PATH", str(path))
    db.init_db()
    return path


def table_names(conn):
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")
    return {r["name"] for r in rows}


def test_init_db_creates_all_tables(temp_db):
    with db.connection() as conn:
        assert table_names(conn) == EXPECTED_TABLES


def test_init_db_can_run_twice(temp_db):
    db.init_db()
    with db.connection() as conn:
        assert table_names(conn) == EXPECTED_TABLES


def test_rows_can_be_read_by_column_name(temp_db):
    with db.transaction() as conn:
        conn.execute("INSERT INTO farmer VALUES ('F-01', 'Test Farmer')")
    with db.connection() as conn:
        row = conn.execute("SELECT * FROM farmer").fetchone()
    assert row["farmer_id"] == "F-01"


def test_transaction_commits_on_success(temp_db):
    with db.transaction() as conn:
        conn.execute("INSERT INTO setting VALUES ('max_booking_hours', '6')")
    assert db.get_setting("max_booking_hours") == "6"


def test_transaction_rolls_back_on_error(temp_db):
    with pytest.raises(RuntimeError):
        with db.transaction() as conn:
            conn.execute("INSERT INTO setting VALUES ('quota_rate', '1.5')")
            raise RuntimeError("something went wrong")
    with pytest.raises(KeyError):
        db.get_setting("quota_rate")


def test_foreign_keys_are_enforced(temp_db):
    with pytest.raises(sqlite3.IntegrityError):
        with db.transaction() as conn:
            conn.execute("INSERT INTO plot VALUES ('P-01', 'F-99', 'D9-O9', 2.0)")


def test_missing_setting_gives_clear_error(temp_db):
    with pytest.raises(KeyError, match="seed"):
        db.get_setting("does_not_exist")
