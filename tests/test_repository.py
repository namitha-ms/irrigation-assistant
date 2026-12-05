"""Tests for data/repository.py, using the seed data."""
from datetime import datetime

import pytest

from data import db
from data import repository as repo


def t(text):
    """Short helper: '2026-12-09 06:00' -> datetime."""
    return datetime.strptime(text, "%Y-%m-%d %H:%M")


def add_booking(plot_id, outlet_id, start, end):
    return repo.insert_booking(plot_id, outlet_id, t(start), t(end))


# ----- time helpers -----

def test_time_conversion_round_trip():
    dt = datetime(2026, 12, 9, 6, 0)
    assert repo.to_db_time(dt) == "2026-12-09T06:00"
    assert repo.from_db_time("2026-12-09T06:00") == dt


# ----- canal setup -----

def test_get_plot_includes_outlet_and_channel(seeded_db):
    plot = repo.get_plot("P-17")
    assert plot["farmer_id"] == "F-07"
    assert plot["outlet_id"] == "D2-O3"
    assert plot["channel_id"] == "D2"
    assert plot["capacity_cusecs"] == 30.0
    assert plot["flow_cusecs"] == 10.0


def test_unknown_ids_return_none(seeded_db):
    assert repo.get_plot("P-99") is None
    assert repo.get_farmer("F-99") is None
    assert repo.get_outlet("X-1") is None
    assert repo.get_booking("B-9999") is None


def test_list_plots_for_farmer(seeded_db):
    assert [p["plot_id"] for p in repo.list_plots_for_farmer("F-07")] == ["P-17"]


def test_get_settings(seeded_db):
    settings = repo.get_settings()
    assert settings["max_booking_hours"] == "6"
    assert settings["rotation_days"] == "7"


def test_reads_work_with_a_given_connection(seeded_db):
    with db.connection() as conn:
        assert repo.get_plot("P-17", conn=conn)["farmer_id"] == "F-07"


# ----- inserting bookings and IDs -----

def test_insert_booking_numbers_from_one(seeded_db):
    first = add_booking("P-17", "D2-O3", "2026-12-09 06:00", "2026-12-09 10:00")
    second = add_booking("P-30", "D2-O1", "2026-12-09 06:00", "2026-12-09 10:00")
    assert (first.booking_id, second.booking_id) == ("B-0001", "B-0002")
    saved = repo.get_booking("B-0001")
    assert (saved.plot_id, saved.start, saved.end, saved.status) == \
        ("P-17", t("2026-12-09 06:00"), t("2026-12-09 10:00"), "active")


def test_insert_inside_failed_transaction_is_rolled_back(seeded_db):
    with pytest.raises(RuntimeError):
        with db.transaction() as conn:
            repo.insert_booking("P-17", "D2-O3", t("2026-12-09 06:00"), t("2026-12-09 10:00"), conn=conn)
            raise RuntimeError("a later check failed")
    assert repo.get_booking("B-0001") is None
    # the number was not used up either
    assert add_booking("P-17", "D2-O3", "2026-12-09 06:00", "2026-12-09 10:00").booking_id == "B-0001"


def test_numbering_restarts_after_reseed(seeded_db):
    from data.seed import seed
    add_booking("P-17", "D2-O3", "2026-12-09 06:00", "2026-12-09 10:00")
    with db.transaction() as conn:
        seed(conn)
    assert add_booking("P-17", "D2-O3", "2026-12-10 06:00", "2026-12-10 10:00").booking_id == "B-0001"


# ----- booking reads -----

def test_overlap_queries_on_outlet(seeded_db):
    add_booking("P-17", "D2-O3", "2026-12-09 06:00", "2026-12-09 10:00")
    clash = repo.list_active_bookings_for_outlet("D2-O3", t("2026-12-09 08:00"), t("2026-12-09 09:00"))
    back_to_back = repo.list_active_bookings_for_outlet("D2-O3", t("2026-12-09 10:00"), t("2026-12-09 11:00"))
    excluded = repo.list_active_bookings_for_outlet("D2-O3", t("2026-12-09 08:00"), t("2026-12-09 09:00"),
                                                    exclude_id="B-0001")
    assert [b.booking_id for b in clash] == ["B-0001"]
    assert back_to_back == []
    assert excluded == []


def test_cancelled_bookings_are_ignored(seeded_db):
    add_booking("P-17", "D2-O3", "2026-12-09 06:00", "2026-12-09 10:00")
    repo.set_booking_status("B-0001", "cancelled")
    assert repo.list_active_bookings_for_plot("P-17", t("2026-12-09 06:00"), t("2026-12-09 10:00")) == []
    assert repo.get_booking("B-0001").status == "cancelled"


def test_bookings_on_channel_include_flow(seeded_db):
    add_booking("P-17", "D2-O3", "2026-12-09 06:00", "2026-12-09 10:00")
    add_booking("P-30", "D2-O1", "2026-12-09 08:00", "2026-12-09 12:00")
    result = repo.list_active_bookings_on_channel("D2", t("2026-12-09 09:00"), t("2026-12-09 09:30"))
    assert [(b.booking_id, flow) for b, flow in result] == [("B-0001", 10.0), ("B-0002", 10.0)]


def test_update_booking_times(seeded_db):
    add_booking("P-17", "D2-O3", "2026-12-09 06:00", "2026-12-09 10:00")
    repo.update_booking_times("B-0001", t("2026-12-11 06:00"), t("2026-12-11 10:00"))
    assert repo.get_booking("B-0001").start == t("2026-12-11 06:00")


def test_hours_booked_counts_active_bookings_in_period(seeded_db):
    add_booking("P-17", "D2-O3", "2026-12-09 06:00", "2026-12-09 10:00")    # B-0001, 4 h
    add_booking("P-17", "D2-O3", "2026-12-10 06:00", "2026-12-10 07:30")    # B-0002, 1.5 h
    add_booking("P-17", "D2-O3", "2026-12-11 06:00", "2026-12-11 08:00")    # B-0003, cancelled below
    add_booking("P-17", "D2-O3", "2026-12-20 06:00", "2026-12-20 08:00")    # B-0004, next week
    repo.set_booking_status("B-0003", "cancelled")
    week = (t("2026-12-07 06:00"), t("2026-12-14 06:00"))
    assert repo.hours_booked("P-17", *week) == 5.5
    assert repo.hours_booked("P-17", *week, exclude_id="B-0001") == 1.5


def test_list_bookings_for_farmer(seeded_db):
    add_booking("P-17", "D2-O3", "2026-12-09 06:00", "2026-12-09 10:00")
    add_booking("P-30", "D2-O1", "2026-12-09 06:00", "2026-12-09 10:00")
    assert [b.booking_id for b in repo.list_bookings_for_farmer("F-07")] == ["B-0001"]


# ----- approval requests, sessions, audit -----

def test_approval_requests(seeded_db):
    request = repo.insert_approval_request("P-17", t("2026-12-12 06:00"), t("2026-12-12 10:00"), "over quota")
    assert (request.request_id, request.status) == ("R-0001", "pending")
    assert [(r.request_id, r.plot_id) for r in repo.list_pending_approvals()] == [("R-0001", "P-17")]


def test_save_and_load_session(seeded_db):
    assert repo.load_session("s1") is None
    repo.save_session("s1", None, '{"a": 1}', "[]")
    repo.save_session("s1", "F-07", '{"a": 2}', '[{"role": "user"}]')   # update
    assert repo.load_session("s1") == {
        "farmer_id": "F-07", "state_json": '{"a": 2}', "messages_json": '[{"role": "user"}]'}


def test_insert_audit_row(seeded_db):
    repo.insert_audit_row("s1", "[]", "SUCCESS", 850)
    with db.connection() as conn:
        row = conn.execute("SELECT * FROM audit_log").fetchone()
    assert (row["session_id"], row["status"], row["tokens_used"]) == ("s1", "SUCCESS", 850)
