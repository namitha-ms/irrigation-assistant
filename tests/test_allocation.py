"""Tests for allocation/allocation.py.

The engine's clock is fixed at Monday 7 Dec 2026, 08:00, so the current
rotation week is Mon 7 Dec 06:00 to Mon 14 Dec 06:00.

Seed data: P-17 (F-07, 4 ha, quota 6 h) on D2-O3; P-30 (F-12, 8 ha, quota 12 h)
on D2-O1; distributary D2 = 30 cusecs; each outlet draws 10 cusecs.
"""
from datetime import date, datetime

import pytest

from allocation.allocation import AllocationEngine, BookingRejected, NotFound
from data import db
from data import repository as repo

NOW = datetime(2026, 12, 7, 8, 0)


def t(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M")


@pytest.fixture
def engine(seeded_db):
    return AllocationEngine(clock=lambda: NOW)


def rules_failed(exc_info):
    return sorted(v.rule for v in exc_info.value.violations)


# ----- rotation and quota -----

def test_current_rotation(engine):
    assert engine.current_rotation() == (t("2026-12-07 06:00"), t("2026-12-14 06:00"))


def test_early_monday_belongs_to_previous_week(seeded_db):
    engine = AllocationEngine(clock=lambda: datetime(2026, 12, 7, 5, 0))
    assert engine.current_rotation() == (t("2026-11-30 06:00"), t("2026-12-07 06:00"))


def test_quota_numbers(engine):
    engine.create_booking("P-17", t("2026-12-08 06:00"), t("2026-12-08 10:00"))
    assert engine.quota_limit("P-17") == 6.0
    assert engine.quota_used("P-17") == 4.0
    assert engine.quota_remaining("P-17") == 2.0


# ----- create_booking (UC1) -----

def test_valid_booking_is_saved(engine):
    booking = engine.create_booking("P-17", t("2026-12-08 06:00"), t("2026-12-08 10:00"))
    assert booking.booking_id == "B-0001"
    assert booking.outlet_id == "D2-O3"
    assert repo.get_booking("B-0001").status == "active"


def test_unknown_plot(engine):
    with pytest.raises(NotFound):
        engine.create_booking("P-99", t("2026-12-08 06:00"), t("2026-12-08 10:00"))


# ----- R2 timing -----

@pytest.mark.parametrize("start, end", [
    ("2026-12-08 06:00", "2026-12-08 13:00"),   # 7 hours: too long
    ("2026-12-08 06:00", "2026-12-08 06:30"),   # 30 minutes: too short
    ("2026-12-08 06:15", "2026-12-08 08:15"),   # not on a half hour
    ("2026-12-07 06:00", "2026-12-07 07:00"),   # in the past
    ("2026-12-14 06:00", "2026-12-14 08:00"),   # next week's rotation
    ("2026-12-08 10:00", "2026-12-08 06:00"),   # ends before it starts
])
def test_timing_rule(engine, start, end):
    with pytest.raises(BookingRejected) as exc:
        engine.create_booking("P-17", t(start), t(end))
    assert "R2" in rules_failed(exc)


def test_six_hours_is_allowed(engine):
    engine.create_booking("P-30", t("2026-12-08 06:00"), t("2026-12-08 12:00"))


# ----- R4 overlap -----

def test_overlap_is_rejected_and_back_to_back_is_allowed(engine):
    engine.create_booking("P-17", t("2026-12-08 06:00"), t("2026-12-08 08:00"))
    with pytest.raises(BookingRejected) as exc:
        engine.create_booking("P-17", t("2026-12-08 07:00"), t("2026-12-08 09:00"))
    assert rules_failed(exc) == ["R4"]
    assert "B-0001" in exc.value.violations[0].message
    engine.create_booking("P-17", t("2026-12-08 08:00"), t("2026-12-08 10:00"))   # starts as the first ends


# ----- R1 capacity -----

def test_capacity_rule(engine):
    with db.transaction() as conn:          # make D2 small enough to fill with two outlets
        conn.execute("UPDATE distributary SET capacity_cusecs = 15 WHERE channel_id = 'D2'")
    engine.create_booking("P-30", t("2026-12-08 06:00"), t("2026-12-08 10:00"))     # D2-O1
    with pytest.raises(BookingRejected) as exc:
        engine.create_booking("P-17", t("2026-12-08 09:00"), t("2026-12-08 11:00"))  # D2-O3, overlaps 09:00-10:00
    assert rules_failed(exc) == ["R1"]
    assert "09:00" in exc.value.violations[0].message
    engine.create_booking("P-17", t("2026-12-08 10:00"), t("2026-12-08 12:00"))     # after it: fine


# ----- R3 quota (UC4) -----

def test_quota_rule(engine):
    engine.create_booking("P-17", t("2026-12-08 06:00"), t("2026-12-08 10:00"))     # 4 of 6 hours
    with pytest.raises(BookingRejected) as exc:
        engine.create_booking("P-17", t("2026-12-11 06:00"), t("2026-12-11 10:00"))  # 4 more
    assert rules_failed(exc) == ["R3"]
    assert "2 of its 6" in exc.value.violations[0].message
    engine.create_booking("P-17", t("2026-12-11 06:00"), t("2026-12-11 08:00"))     # exactly the 2 left


def test_all_failed_rules_are_reported_together(engine):
    with pytest.raises(BookingRejected) as exc:
        engine.create_booking("P-17", t("2026-12-07 06:15"), t("2026-12-07 14:15"))  # past, odd time, 8 h
    assert rules_failed(exc) == ["R2", "R3"]


# ----- reschedule and cancel (UC5), R5 -----

def test_reschedule_keeps_the_booking_id(engine):
    engine.create_booking("P-17", t("2026-12-08 06:00"), t("2026-12-08 10:00"))
    moved = engine.reschedule("B-0001", t("2026-12-10 06:00"), t("2026-12-10 10:00"))
    assert moved.booking_id == "B-0001"
    assert repo.get_booking("B-0001").start == t("2026-12-10 06:00")
    assert engine.quota_used("P-17") == 4.0           # the old slot no longer counts


def test_reschedule_into_its_own_time_is_allowed(engine):
    engine.create_booking("P-17", t("2026-12-08 06:00"), t("2026-12-08 10:00"))
    engine.reschedule("B-0001", t("2026-12-08 07:00"), t("2026-12-08 11:00"))


def test_change_too_close_to_start_is_rejected(engine):
    engine.create_booking("P-17", t("2026-12-07 09:00"), t("2026-12-07 11:00"))   # starts 1 h from now
    with pytest.raises(BookingRejected) as exc:
        engine.reschedule("B-0001", t("2026-12-10 06:00"), t("2026-12-10 08:00"))
    assert rules_failed(exc) == ["R5"]
    with pytest.raises(BookingRejected):
        engine.cancel("B-0001")
    assert repo.get_booking("B-0001").start == t("2026-12-07 09:00")   # nothing changed


def test_cancel_frees_the_slot(engine):
    engine.create_booking("P-17", t("2026-12-08 06:00"), t("2026-12-08 10:00"))
    assert engine.cancel("B-0001").status == "cancelled"
    assert engine.quota_used("P-17") == 0.0
    engine.create_booking("P-17", t("2026-12-08 06:00"), t("2026-12-08 10:00"))   # slot free again


def test_cancel_unknown_booking(engine):
    with pytest.raises(NotFound):
        engine.cancel("B-0099")


# ----- free slots (UC3, UC6) -----

def test_find_free_slots_skips_booked_time(engine):
    engine.create_booking("P-17", t("2026-12-08 06:00"), t("2026-12-08 10:00"))
    slots = engine.find_free_slots("D2-O3", date(2026, 12, 8), hours=4)
    assert [(s.start, s.end) for s in slots] == [
        (t("2026-12-08 00:00"), t("2026-12-08 04:00")),
        (t("2026-12-08 10:00"), t("2026-12-08 14:00")),
        (t("2026-12-08 14:00"), t("2026-12-08 18:00")),
    ]


def test_find_free_slots_in_a_time_window(engine):
    slots = engine.find_free_slots("D2-O3", date(2026, 12, 12), hours=6, window=("12:00", "18:00"))
    assert [(s.start, s.end) for s in slots] == [(t("2026-12-12 12:00"), t("2026-12-12 18:00"))]


def test_find_free_slots_never_suggests_the_past(engine):
    slots = engine.find_free_slots("D2-O3", date(2026, 12, 7), hours=2, limit=1)
    assert slots[0].start >= NOW


def test_free_slots_pass_the_rules_when_rechecked(engine):
    engine.create_booking("P-30", t("2026-12-09 08:00"), t("2026-12-09 12:00"))
    for slot in engine.find_free_slots("D2-O3", date(2026, 12, 9), hours=4, days=2, plot_id="P-17"):
        assert engine.check_booking("P-17", slot.start, slot.end) == []


# ----- approval requests (UC4) -----

def test_approval_request_for_quota_breach(engine):
    engine.create_booking("P-17", t("2026-12-08 06:00"), t("2026-12-08 10:00"))
    request = engine.create_approval_request("P-17", t("2026-12-11 06:00"), t("2026-12-11 10:00"), "over quota")
    assert (request.request_id, request.status) == ("R-0001", "pending")
    assert repo.get_booking("B-0002") is None          # nothing was booked


def test_approval_request_still_needs_the_other_rules(engine):
    with pytest.raises(BookingRejected) as exc:
        engine.create_approval_request("P-17", t("2026-12-08 06:00"), t("2026-12-08 14:00"), "too long")
    assert "R2" in rules_failed(exc)
def test_booking_with_microseconds_is_rejected(engine):
    start = datetime(2026, 12, 8, 10, 0, 0, 500000)
    end = datetime(2026, 12, 8, 12, 0, 0)

    with pytest.raises(BookingRejected) as exc:
        engine.create_booking("P-17", start, end)

    assert "R2" in rules_failed(exc)