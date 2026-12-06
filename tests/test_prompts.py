"""Tests for agent/prompts.py: plain functions, no LLM involved."""
from datetime import datetime

from agent.prompts import SYSTEM_PROMPT, build_context
from shared.models import Booking, DialogueState, FarmerProfile, PendingAction

NOW = datetime(2026, 12, 7, 8, 0)
ROTATION = (datetime(2026, 12, 7, 6, 0), datetime(2026, 12, 14, 6, 0))


def profile(**overrides):
    values = dict(
        farmer_id="F-07", name="Farmer 07",
        plots=[{"plot_id": "P-17", "area_ha": 4.0, "outlet_id": "D2-O3",
                "quota_limit": 6.0, "quota_used": 4.0, "quota_remaining": 2.0}],
        quota_hours=6.0, quota_used=4.0,
        upcoming=[Booking("B-0001", "P-17", "D2-O3", datetime(2026, 12, 8, 6, 0), datetime(2026, 12, 8, 10, 0), "active")],
    )
    values.update(overrides)
    return FarmerProfile(**values)


def test_system_prompt_covers_the_key_rules():
    for phrase in ("book_slot", "AWAITING_CONFIRMATION", "Never say that something was booked",
                   "farmer ID", "decline", "call book_slot straight away", "Do not ask the farmer to confirm first"):
        assert phrase in SYSTEM_PROMPT


def test_context_for_unidentified_farmer():
    text = build_context(None, DialogueState(), NOW, ROTATION)
    assert "Mon 7 Dec 2026, 08:00" in text
    assert "not identified yet" in text
    assert "Rotation week: Mon 7 Dec, 06:00 to Mon 14 Dec, 06:00" in text


def test_context_with_profile():
    text = build_context(profile(), DialogueState(farmer_id="F-07"), NOW)
    assert "Farmer: F-07" in text
    assert "P-17: 4 ha on outlet D2-O3; quota 6 h this week, 4 h used, 2 h left" in text
    assert "B-0001: plot P-17, Tue 8 Dec, 06:00-10:00" in text


def test_context_includes_the_conversation_state():
    state = DialogueState(farmer_id="F-07", booking_in_focus="B-0001",
                          pending=PendingAction("book_slot", {}, "book plot P-17 on outlet D2-O3 for Thu 10 Dec, 06:00–10:00"),
                          known_details={"date": "2026-12-10"})
    text = build_context(profile(), state, NOW)
    assert "Waiting for the farmer to say yes or no to: book plot P-17" in text
    assert "Booking being discussed: B-0001" in text
    assert "date=2026-12-10" in text


def test_usual_slot_is_only_a_suggestion():
    text = build_context(profile(usual_slot={"plot_id": "P-17", "start": "06:00", "hours": 4.0, "times_booked": 3}),
                         DialogueState(farmer_id="F-07"), NOW)
    assert "Usual slot: plot P-17 at 06:00 for 4 h" in text
    assert "never book it without asking" in text


def test_context_without_bookings():
    assert "Upcoming bookings: none" in build_context(profile(upcoming=[]), DialogueState(), NOW)
