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


def booking_count():
    with db.connection() as conn:
        return conn.execute("SELECT COUNT(*) FROM booking").fetchone()[0]


# ----- schema -----

def test_book_slot_schema_is_offered():
    names = [s["function"]["name"] for s in TOOL_SCHEMAS]
    assert names == ["book_slot"]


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


def test_tools_not_built_yet_fail_cleanly(tools, state):
    result = tools.execute("cancel_booking", {"booking_id": "B-0001"}, state)
    assert result.status == Status.FAILED
    assert "not available yet" in result.message


# ----- rule failures come back as FAILED with help -----

def test_timing_failure(tools, state):
    result = book(tools, state, hours=7)
    assert result.status == Status.FAILED
    assert "(R2)" in result.message
    assert result.pending is None


def test_overlap_failure_suggests_alternatives(tools, state):
    state.pending = book(tools, state).pending
    tools.confirm_pending(state)                     # B-0001: Tue 06:00-10:00
    result = book(tools, state, start_time="08:00", hours=2)
    assert result.status == Status.FAILED
    assert "(R4)" in result.message
    assert result.data["alternatives"]               # e.g. "Tue 8 Dec, 00:00–02:00"


def test_quota_failure_reports_hours_left(tools, state):
    state.pending = book(tools, state).pending
    tools.confirm_pending(state)                     # 4 of 6 hours used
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
