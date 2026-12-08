"""Tests for tools/tools.py.

The engine's clock is fixed at Monday 7 Dec 2026, 08:00 (rotation week
Mon 7 Dec 06:00 to Mon 14 Dec 06:00). F-07 owns P-17 (quota 6 h) on D2-O3.
"""
import sqlite3
from datetime import datetime

import pytest

from allocation.allocation import AllocationEngine
from data import db
from data import repository as repo
from shared.models import DialogueState, Status
from tools.tools import TOOL_SCHEMAS, ToolExecutor

NOW = datetime(2026, 12, 7, 8, 0)
ALL_TOOL_NAMES = ["get_my_bookings", "check_availability", "book_slot",
                  "reschedule_booking", "cancel_booking", "request_approval"]


@pytest.fixture
def tools(seeded_db):
    return ToolExecutor(AllocationEngine(clock=lambda: NOW))


@pytest.fixture
def state():
    return DialogueState(farmer_id="F-07")


def book(tools, state, **overrides):
    args = {"plot_id": "P-17", "date": "2026-12-08", "start_time": "06:00", "hours": 4}
    args.update(overrides)
    return tools.execute("book_slot", args, state)


def make_booking(tools, state, **overrides):
    """Book + confirm. Returns the booking_id."""
    state.pending = book(tools, state, **overrides).pending
    result = tools.confirm_pending(state)
    state.pending = None
    assert result.status == Status.SUCCESS, result.message
    return result.data["booking_id"]


def booking_count():
    with db.connection() as conn:
        return conn.execute("SELECT COUNT(*) FROM booking").fetchone()[0]


def approval_count():
    with db.connection() as conn:
        return conn.execute("SELECT COUNT(*) FROM approval_request").fetchone()[0]


# ----- schema -----

def test_all_tools_are_offered():
    names = [s["function"]["name"] for s in TOOL_SCHEMAS]
    assert names == ALL_TOOL_NAMES


def test_every_schema_has_required_fields():
    for schema in TOOL_SCHEMAS:
        fn = schema["function"]
        assert schema["type"] == "function"
        assert fn["name"] and fn["description"]
        assert fn["parameters"]["type"] == "object"


# ----- UC1: hold, then confirm -----

def test_book_slot_holds_the_booking_until_confirmed(tools, state):
    result = book(tools, state)
    assert result.status == Status.AWAITING_CONFIRMATION
    assert result.pending.tool_name == "book_slot"
    assert "Tue 8 Dec, 06:00–10:00" in result.pending.summary
    assert booking_count() == 0                      # nothing saved yet


def test_confirm_pending_saves_the_booking(tools, state):
    state.pending = book(tools, state).pending
    result = tools.confirm_pending(state)
    assert result.status == Status.SUCCESS
    assert result.data["booking_id"] == "B-0001"
    assert result.data["quota_remaining"] == 2.0
    assert result.simulated == ["SMS confirmation"]
    assert repo.get_booking("B-0001").plot_id == "P-17"


def test_plot_id_is_normalised(tools, state):
    assert book(tools, state, plot_id=" p-17 ").status == Status.AWAITING_CONFIRMATION


# ----- identification and ownership -----

def test_farmer_must_be_identified_first(tools):
    result = book(tools, DialogueState())
    assert result.status == Status.FAILED
    assert "farmer ID" in result.message


def test_cannot_book_someone_elses_plot(tools, state):
    result = book(tools, state, plot_id="P-30")      # belongs to F-12
    assert result.status == Status.FAILED
    assert "not registered to F-07" in result.message
    assert result.data["farmer_plots"] == ["P-17"]


def test_unknown_plot(tools, state):
    result = book(tools, state, plot_id="P-99")
    assert result.status == Status.FAILED
    assert "P-99" in result.message


# ----- bad arguments -----

def test_all_argument_problems_are_reported(tools, state):
    result = tools.execute("book_slot", {"plot_id": "P-17", "date": "8 Dec", "start_time": "6am"}, state)
    assert result.status == Status.FAILED
    for problem in ("date must be YYYY-MM-DD", "start_time must be HH:MM", "hours must be a number"):
        assert problem in result.message


def test_unknown_tool(tools, state):
    assert tools.execute("open_gate", {}, state).status == Status.FAILED


# ----- rule failures come back as FAILED with help -----

def test_timing_failure(tools, state):
    result = book(tools, state, hours=7)
    assert result.status == Status.FAILED
    assert "(R2)" in result.message
    assert result.pending is None


def test_overlap_failure_suggests_alternatives(tools, state):
    make_booking(tools, state)                       # B-0001: Tue 06:00-10:00
    result = book(tools, state, start_time="08:00", hours=2)
    assert result.status == Status.FAILED
    assert "(R4)" in result.message
    assert result.data["alternatives"]               # e.g. "Tue 8 Dec, 00:00–02:00"


def test_quota_failure_reports_hours_left(tools, state):
    make_booking(tools, state)                       # 4 of 6 hours used
    result = book(tools, state, date="2026-12-11", hours=4)
    assert result.status == Status.FAILED
    assert "(R3)" in result.message
    assert result.data["quota_remaining"] == 2.0


# ----- confirmation edge cases -----

def test_confirm_with_nothing_pending(tools, state):
    assert tools.confirm_pending(state).status == Status.FAILED


def test_slot_taken_between_hold_and_confirm(tools, state):
    state.pending = book(tools, state).pending       # held, not saved
    other = DialogueState(farmer_id="F-07")
    other.pending = book(tools, other).pending
    assert tools.confirm_pending(other).status == Status.SUCCESS   # someone else confirms first
    result = tools.confirm_pending(state)
    assert result.status == Status.FAILED
    assert "Not booked" in result.message
    assert booking_count() == 1                      # never double-booked


def test_database_error_never_claims_success(tools, state, monkeypatch):
    state.pending = book(tools, state).pending

    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(tools.engine, "create_booking", broken)
    result = tools.confirm_pending(state)
    assert result.status == Status.FAILED
    assert "Nothing was booked" in result.message


# ======================================================================
# get_my_bookings
# ======================================================================

def test_get_my_bookings_empty(tools, state):
    result = tools.execute("get_my_bookings", {}, state)
    assert result.status == Status.SUCCESS
    assert result.data["bookings"] == []
    assert "no bookings" in result.message


def test_get_my_bookings_lists_only_own_bookings(tools, state):
    booking_id = make_booking(tools, state)
    # Another farmer books on a different outlet; must not appear.
    other = DialogueState(farmer_id="F-12")
    other.pending = tools.execute(
        "book_slot",
        {"plot_id": "P-30", "date": "2026-12-09", "start_time": "06:00", "hours": 4},
        other,
    ).pending
    tools.confirm_pending(other)

    result = tools.execute("get_my_bookings", {}, state)
    assert result.status == Status.SUCCESS
    assert [b["booking_id"] for b in result.data["bookings"]] == [booking_id]


def test_get_my_bookings_by_date_range(tools, state):
    make_booking(tools, state, date="2026-12-08")    # Tuesday
    make_booking(tools, state, date="2026-12-11", start_time="06:00", hours=2)  # Friday, within quota

    result = tools.execute(
        "get_my_bookings",
        {"from_date": "2026-12-11", "to_date": "2026-12-11"},
        state,
    )
    assert result.status == Status.SUCCESS
    assert len(result.data["bookings"]) == 1
    assert result.data["bookings"][0]["start"].startswith("2026-12-11")


def test_get_my_bookings_bad_date(tools, state):
    result = tools.execute("get_my_bookings", {"from_date": "not-a-date"}, state)
    assert result.status == Status.FAILED
    assert "from_date must be YYYY-MM-DD" in result.message


# ======================================================================
# check_availability
# ======================================================================

def test_check_availability_returns_slots(tools, state):
    result = tools.execute(
        "check_availability",
        {"plot_id": "P-17", "date": "2026-12-08", "hours": 2},
        state,
    )
    assert result.status == Status.SUCCESS
    assert result.data["slots"]
    assert result.data["plot_id"] == "P-17"
    assert result.data["outlet_id"] == "D2-O3"


def test_check_availability_scoped_to_window(tools, state):
    result = tools.execute(
        "check_availability",
        {"plot_id": "P-17", "date": "2026-12-08", "hours": 2,
         "window": ["12:00", "18:00"]},
        state,
    )
    assert result.status == Status.SUCCESS
    for slot in result.data["slots"]:
        # Slot start times must fall inside the window.
        assert "T12:" in slot["start"] or "T13:" in slot["start"] \
            or "T14:" in slot["start"] or "T15:" in slot["start"] \
            or "T16:" in slot["start"]


def test_check_availability_cannot_cross_farmer(tools, state):
    result = tools.execute(
        "check_availability",
        {"plot_id": "P-30", "date": "2026-12-08", "hours": 2},
        state,
    )
    assert result.status == Status.FAILED
    assert "not registered to F-07" in result.message


def test_check_availability_bad_window(tools, state):
    result = tools.execute(
        "check_availability",
        {"plot_id": "P-17", "date": "2026-12-08", "hours": 2, "window": ["12:00"]},
        state,
    )
    assert result.status == Status.FAILED
    assert "window" in result.message


# ======================================================================
# reschedule_booking
# ======================================================================

def test_reschedule_holds_until_confirmed(tools, state):
    booking_id = make_booking(tools, state)
    result = tools.execute(
        "reschedule_booking",
        {"booking_id": booking_id, "date": "2026-12-09", "start_time": "06:00"},
        state,
    )
    assert result.status == Status.AWAITING_CONFIRMATION
    assert result.pending.tool_name == "reschedule_booking"
    # Original booking unchanged on disk.
    assert repo.get_booking(booking_id).start.day == 8


def test_reschedule_confirm_moves_the_booking(tools, state):
    booking_id = make_booking(tools, state)
    state.pending = tools.execute(
        "reschedule_booking",
        {"booking_id": booking_id, "date": "2026-12-09", "start_time": "06:00"},
        state,
    ).pending
    result = tools.confirm_pending(state)
    assert result.status == Status.SUCCESS
    assert result.data["booking_id"] == booking_id
    moved = repo.get_booking(booking_id)
    assert moved.start.day == 9
    assert (moved.end - moved.start).total_seconds() == 4 * 3600   # same duration


def test_reschedule_with_new_duration(tools, state):
    booking_id = make_booking(tools, state)
    state.pending = tools.execute(
        "reschedule_booking",
        {"booking_id": booking_id, "date": "2026-12-09", "start_time": "06:00", "hours": 2},
        state,
    ).pending
    tools.confirm_pending(state)
    moved = repo.get_booking(booking_id)
    assert (moved.end - moved.start).total_seconds() == 2 * 3600


def test_reschedule_wrong_owner(tools, state):
    other = DialogueState(farmer_id="F-12")
    other.pending = tools.execute(
        "book_slot",
        {"plot_id": "P-30", "date": "2026-12-09", "start_time": "06:00", "hours": 4},
        other,
    ).pending
    tools.confirm_pending(other)                     # F-12's booking B-0001

    result = tools.execute(
        "reschedule_booking",
        {"booking_id": "B-0001", "date": "2026-12-10", "start_time": "06:00"},
        state,                                        # F-07 tries to move it
    )
    assert result.status == Status.FAILED
    assert "not registered to F-07" in result.message


def test_reschedule_unknown_booking(tools, state):
    result = tools.execute(
        "reschedule_booking",
        {"booking_id": "B-9999", "date": "2026-12-09", "start_time": "06:00"},
        state,
    )
    assert result.status == Status.FAILED
    assert "does not exist" in result.message


# ======================================================================
# cancel_booking
# ======================================================================

def test_cancel_holds_until_confirmed(tools, state):
    booking_id = make_booking(tools, state)
    result = tools.execute("cancel_booking", {"booking_id": booking_id}, state)
    assert result.status == Status.AWAITING_CONFIRMATION
    assert result.pending.tool_name == "cancel_booking"
    assert repo.get_booking(booking_id).status == "active"       # not yet cancelled


def test_cancel_confirm_cancels_the_booking(tools, state):
    booking_id = make_booking(tools, state)
    state.pending = tools.execute(
        "cancel_booking", {"booking_id": booking_id}, state,
    ).pending
    result = tools.confirm_pending(state)
    assert result.status == Status.SUCCESS
    assert result.simulated == ["SMS confirmation"]
    assert repo.get_booking(booking_id).status == "cancelled"


def test_cancel_wrong_owner(tools, state):
    other = DialogueState(farmer_id="F-12")
    other.pending = tools.execute(
        "book_slot",
        {"plot_id": "P-30", "date": "2026-12-09", "start_time": "06:00", "hours": 4},
        other,
    ).pending
    tools.confirm_pending(other)                     # F-12's booking B-0001

    result = tools.execute("cancel_booking", {"booking_id": "B-0001"}, state)
    assert result.status == Status.FAILED
    assert "not registered to F-07" in result.message


def test_cancel_outside_change_window(tools, state):
    # Booking on Monday (today) 09:00; now is Mon 08:00 with 2h deadline => already past.
    booking_id = make_booking(tools, state, date="2026-12-07", start_time="09:00", hours=1)
    result = tools.execute("cancel_booking", {"booking_id": booking_id}, state)
    assert result.status == Status.FAILED
    assert "(R5)" in result.message


def test_cancel_already_cancelled_booking(tools, state):
    booking_id = make_booking(tools, state)
    state.pending = tools.execute(
        "cancel_booking", {"booking_id": booking_id}, state,
    ).pending
    tools.confirm_pending(state)
    result = tools.execute("cancel_booking", {"booking_id": booking_id}, state)
    assert result.status == Status.FAILED
    assert "not active" in result.message


# ======================================================================
# request_approval
# ======================================================================

def test_request_approval_holds_until_confirmed(tools, state):
    # Use up the 6h quota first so a 2h request on another day goes over.
    make_booking(tools, state, date="2026-12-08", hours=4)
    make_booking(tools, state, date="2026-12-09", start_time="06:00", hours=2)

    result = tools.execute(
        "request_approval",
        {"plot_id": "P-17", "date": "2026-12-10", "start_time": "06:00",
         "hours": 2, "reason": "extra irrigation after dry spell"},
        state,
    )
    assert result.status == Status.AWAITING_CONFIRMATION
    assert result.pending.tool_name == "request_approval"
    assert approval_count() == 0


def test_request_approval_confirm_records_pending(tools, state):
    make_booking(tools, state, date="2026-12-08", hours=4)
    make_booking(tools, state, date="2026-12-09", start_time="06:00", hours=2)

    state.pending = tools.execute(
        "request_approval",
        {"plot_id": "P-17", "date": "2026-12-10", "start_time": "06:00",
         "hours": 2, "reason": "extra irrigation after dry spell"},
        state,
    ).pending
    result = tools.confirm_pending(state)
    assert result.status == Status.PENDING_APPROVAL
    assert result.data["request_id"].startswith("R-")
    assert result.data["status"] == "pending"
    assert approval_count() == 1


def test_request_approval_rejects_blocking_rule(tools, state):
    # 7 hours is over the R2 max booking length; the request has no chance.
    result = tools.execute(
        "request_approval",
        {"plot_id": "P-17", "date": "2026-12-08", "start_time": "06:00",
         "hours": 7, "reason": "extra water"},
        state,
    )
    assert result.status == Status.FAILED
    assert "(R2)" in result.message
    assert approval_count() == 0


def test_request_approval_missing_reason(tools, state):
    result = tools.execute(
        "request_approval",
        {"plot_id": "P-17", "date": "2026-12-10", "start_time": "06:00", "hours": 2},
        state,
    )
    assert result.status == Status.FAILED
    assert "reason is missing" in result.message


# ======================================================================
# Confirmation dispatch for every change tool
# ======================================================================

def test_database_error_on_reschedule_confirm_never_claims_success(tools, state, monkeypatch):
    booking_id = make_booking(tools, state)
    state.pending = tools.execute(
        "reschedule_booking",
        {"booking_id": booking_id, "date": "2026-12-09", "start_time": "06:00"},
        state,
    ).pending

    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(tools.engine, "reschedule", broken)
    result = tools.confirm_pending(state)
    assert result.status == Status.FAILED
    assert "Nothing was booked" in result.message
