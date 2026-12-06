"""Tests for memory/memory.py.

The engine's clock is fixed at Monday 7 Dec 2026, 08:00 (rotation week
Mon 7 Dec 06:00 to Mon 14 Dec 06:00). F-07 owns P-17 (quota 6 h) on D2-O3.
"""
from datetime import datetime

import pytest

from allocation.allocation import AllocationEngine
from data import repository as repo
from memory.memory import MemoryManager
from shared.models import DialogueState, PendingAction

NOW = datetime(2026, 12, 7, 8, 0)


def t(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M")


@pytest.fixture
def memory(seeded_db):
    return MemoryManager(engine=AllocationEngine(clock=lambda: NOW), recent_limit=6)


# ----- session memory -----

def test_new_session_starts_empty(memory):
    session = memory.load("new-session")
    assert session.state == DialogueState()
    assert session.recent_messages == []


def test_state_and_messages_survive_a_round_trip(memory):
    session = memory.load("s1")
    session.state.farmer_id = "F-07"
    session.state.booking_in_focus = "B-0001"
    session.state.known_details = {"date": "2026-12-08", "hours": 4}
    session.state.pending = PendingAction("book_slot", {"plot_id": "P-17"}, "book plot P-17")
    memory.add_message(session, "user", "Book 4 hours for P-17 on Tuesday")
    memory.add_message(session, "assistant", "Shall I book plot P-17?")
    memory.save("s1", session)

    loaded = memory.load("s1")
    assert loaded.state == session.state                 # including the pending action
    assert [m["role"] for m in loaded.recent_messages] == ["user", "assistant"]


def test_only_the_last_six_messages_are_kept(memory):
    session = memory.load("s1")
    for i in range(10):
        memory.add_message(session, "user", f"message {i}")
    memory.save("s1", session)
    assert [m["content"] for m in memory.load("s1").recent_messages] == [f"message {i}" for i in range(4, 10)]


def test_saving_twice_updates_the_session(memory):
    session = memory.load("s1")
    memory.save("s1", session)
    session.state.farmer_id = "F-07"
    memory.save("s1", session)
    assert memory.load("s1").state.farmer_id == "F-07"


def test_damaged_session_data_starts_fresh(memory):
    repo.save_session("s1", None, "{not valid json", "[]")
    assert memory.load("s1").state == DialogueState()


# ----- farmer profile -----

def test_profile_for_new_farmer(memory):
    profile = memory.get_farmer_profile("F-07")
    assert profile.name == "Farmer 07"
    assert profile.plots == [{"plot_id": "P-17", "area_ha": 4.0, "outlet_id": "D2-O3",
                              "quota_limit": 6.0, "quota_used": 0.0, "quota_remaining": 6.0}]
    assert (profile.quota_hours, profile.quota_used) == (6.0, 0.0)
    assert profile.upcoming == []
    assert profile.usual_slot is None


def test_profile_shows_quota_and_upcoming_bookings(memory):
    repo.insert_booking("P-17", "D2-O3", t("2026-12-08 06:00"), t("2026-12-08 10:00"))   # upcoming, 4 h
    cancelled = repo.insert_booking("P-17", "D2-O3", t("2026-12-09 06:00"), t("2026-12-09 07:00"))
    repo.set_booking_status(cancelled.booking_id, "cancelled")
    profile = memory.get_farmer_profile("F-07")
    assert profile.plots[0]["quota_used"] == 4.0
    assert profile.plots[0]["quota_remaining"] == 2.0
    assert [b.booking_id for b in profile.upcoming] == ["B-0001"]


def test_unknown_farmer(memory):
    assert memory.get_farmer_profile("F-99") is None


# ----- usual slot -----

def test_usual_slot_needs_two_matching_past_bookings(memory):
    repo.insert_booking("P-17", "D2-O3", t("2026-11-23 06:00"), t("2026-11-23 10:00"))
    assert memory.usual_slot("F-07") is None                  # only once so far
    repo.insert_booking("P-17", "D2-O3", t("2026-11-30 06:00"), t("2026-11-30 10:00"))
    repo.insert_booking("P-17", "D2-O3", t("2026-12-01 14:00"), t("2026-12-01 16:00"))
    assert memory.usual_slot("F-07") == {"plot_id": "P-17", "start": "06:00", "hours": 4.0, "times_booked": 2}


def test_future_bookings_do_not_count_as_usual(memory):
    repo.insert_booking("P-17", "D2-O3", t("2026-12-08 06:00"), t("2026-12-08 10:00"))
    repo.insert_booking("P-17", "D2-O3", t("2026-12-10 06:00"), t("2026-12-10 10:00"))
    assert memory.usual_slot("F-07") is None
