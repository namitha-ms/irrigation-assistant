"""Tests for agent/agent.py, using a scripted FakeLLM (no Groq calls).

The engine's clock is fixed at Monday 7 Dec 2026, 08:00 (rotation week
Mon 7 Dec 06:00 to Mon 14 Dec 06:00). F-07 (Farmer 07) owns P-17 on D2-O3.
"""
from datetime import datetime

import pytest

from agent.agent import Agent
from agent.llm import LLMError
from allocation.allocation import AllocationEngine
from conftest import FakeLLM, llm_text, llm_tool
from data import db
from data import repository as repo
from memory.memory import MemoryManager
from shared.models import Status
from tools.tools import ToolExecutor

NOW = datetime(2026, 12, 7, 8, 0)
BOOK_ARGS = {"plot_id": "P-17", "date": "2026-12-08", "start_time": "06:00", "hours": 4}
QUESTION = "Shall I book plot P-17 on outlet D2-O3 for Tue 8 Dec, 06:00-10:00?"


def make_agent(*responses):
    engine = AllocationEngine(clock=lambda: NOW)
    llm = FakeLLM(*responses)
    agent = Agent(llm, MemoryManager(engine=engine, recent_limit=6), ToolExecutor(engine))
    return agent, llm


def booking_count():
    with db.connection() as conn:
        return conn.execute("SELECT COUNT(*) FROM booking").fetchone()[0]


def session(agent, session_id="s1"):
    return agent.memory.load(session_id)


# ----- UC1: request, confirmation question, yes -----

def test_uc1_booking_with_confirmation(seeded_db):
    agent, llm = make_agent(llm_tool("book_slot", BOOK_ARGS), llm_text(QUESTION))

    first = agent.handle_message("s1", "I'm F-07. Book 4 hours for plot P-17 on Tuesday 8 Dec from 6 am.")
    assert first.response.reply == QUESTION
    assert first.response.status is None                  # a question has no result label
    assert first.tools_called == [{"name": "book_slot", "arguments": BOOK_ARGS,
                                   "status": "AWAITING_CONFIRMATION"}]
    assert first.tokens_used == 250
    assert booking_count() == 0                           # nothing saved yet
    assert session(agent).state.pending.tool_name == "book_slot"

    second = agent.handle_message("s1", "Yes please")      # no LLM call: the script is empty
    assert second.response.status == Status.SUCCESS
    assert "Booked B-0001" in second.response.reply
    assert "SMS confirmation: SIMULATED, not sent." in second.response.reply
    state = session(agent).state
    assert state.pending is None
    assert state.booking_in_focus == "B-0001"
    assert repo.get_booking("B-0001").plot_id == "P-17"
    assert len(llm.calls) == 2


def test_no_cancels_the_pending_action(seeded_db):
    agent, _ = make_agent(llm_tool("book_slot", BOOK_ARGS), llm_text(QUESTION))
    agent.handle_message("s1", "F-07 here. Book P-17 Tuesday 6 am for 4 hours")
    turn = agent.handle_message("s1", "no")
    assert "not booked anything" in turn.response.reply
    assert session(agent).state.pending is None
    assert booking_count() == 0


def test_change_request_while_pending_goes_to_the_llm(seeded_db):
    new_args = dict(BOOK_ARGS, start_time="07:00")
    agent, llm = make_agent(llm_tool("book_slot", BOOK_ARGS), llm_text(QUESTION),
                            llm_tool("book_slot", new_args),
                            llm_text("Shall I book plot P-17 for Tue 8 Dec, 07:00-11:00?"))
    agent.handle_message("s1", "F-07. Book P-17 Tuesday 6 am for 4 hours")
    turn = agent.handle_message("s1", "ok but make it 7 am instead")
    assert "07:00-11:00" in turn.response.reply
    assert session(agent).state.pending.args["start"] == "2026-12-08T07:00"   # new action replaces the old
    assert booking_count() == 0
    assert len(llm.calls) == 4


@pytest.mark.parametrize("text, expected", [
    ("yes", "yes"), ("Yes please", "yes"), ("ok", "yes"), ("go ahead", "yes"), ("haan", "yes"),
    ("no", "no"), ("No thanks", "no"), ("cancel", "no"),
    ("yes but at 7", None), ("ok, make it Wednesday", None), ("what is my quota", None), ("maybe", None),
])
def test_yes_or_no(text, expected):
    assert Agent._yes_or_no(text) == expected


# ----- farmer identification -----

def test_farmer_id_is_recognised_in_different_forms(seeded_db):
    agent, _ = make_agent(llm_text("Hello Farmer 07, how can I help?"))
    agent.handle_message("s1", "hi this is f7")
    assert session(agent).state.farmer_id == "F-07"


def test_unknown_farmer_id_gets_a_reply_without_the_llm(seeded_db):
    agent, llm = make_agent()
    turn = agent.handle_message("s1", "I am F-99, book water for me")
    assert "could not find farmer ID F-99" in turn.response.reply
    assert llm.calls == []
    assert session(agent).state.farmer_id is None


def test_context_tells_the_llm_who_the_farmer_is(seeded_db):
    agent, llm = make_agent(llm_text("How can I help?"))
    agent.handle_message("s1", "F-07 here")
    messages, tools = llm.calls[0]
    assert "Farmer: F-07 (Farmer 07)" in messages[1]["content"]
    assert [t["function"]["name"] for t in tools] == [
        "get_my_bookings", "check_availability", "book_slot",
        "reschedule_booking", "cancel_booking", "request_approval",
    ]


# ----- reply checks -----

def test_false_claim_of_booking_is_replaced(seeded_db):
    too_long = dict(BOOK_ARGS, hours=8)
    agent, _ = make_agent(llm_tool("book_slot", too_long), llm_text("Done! Your slot is booked."))
    turn = agent.handle_message("s1", "F-07. Book P-17 Tuesday 6 am for 8 hours")
    assert turn.response.status == Status.FAILED
    assert "booked" not in turn.response.reply.replace("cannot be booked", "")
    assert turn.response.reply.startswith("Sorry, that did not work")
    assert booking_count() == 0


def test_confirmation_must_be_asked_as_a_question(seeded_db):
    agent, _ = make_agent(llm_tool("book_slot", BOOK_ARGS), llm_text("Okay, all set for Tuesday."))
    turn = agent.handle_message("s1", "F-07. Book P-17 Tuesday 6 am for 4 hours")
    assert turn.response.reply == "Shall I book plot P-17 on outlet D2-O3 for Tue 8 Dec, 06:00–10:00?"


def test_odd_characters_are_cleaned(seeded_db):
    agent, _ = make_agent(llm_text("Plot P‑17 has 6 hours left?"))
    turn = agent.handle_message("s1", "F-07: how much quota do I have")
    assert turn.response.reply == "Plot P-17 has 6 hours left?"


# ----- failures and limits -----

def test_llm_unavailable_gives_failed_and_books_nothing(seeded_db):
    agent, _ = make_agent(LLMError("both models rate limited"))
    turn = agent.handle_message("s1", "F-07. Book P-17 Tuesday 6 am for 4 hours")
    assert turn.response.status == Status.FAILED
    assert "Nothing was booked" in turn.response.reply
    assert booking_count() == 0


def test_tool_call_limit(seeded_db):
    agent, llm = make_agent(*[llm_tool("book_slot", BOOK_ARGS, call_id=f"c{i}") for i in range(3)],
                            llm_text(QUESTION))
    agent.handle_message("s1", "F-07. Book P-17 Tuesday 6 am for 4 hours")
    assert len(llm.calls) == 4
    assert llm.calls[-1][1] is None                         # final call is made without tools


def test_unexpected_error_never_crashes(seeded_db, monkeypatch):
    agent, _ = make_agent()
    monkeypatch.setattr(agent.memory, "load", lambda session_id: 1 / 0)
    turn = agent.handle_message("s1", "hello")
    assert turn.response.status == Status.FAILED


# ----- memory -----

def test_messages_are_remembered_for_the_next_turn(seeded_db):
    agent, llm = make_agent(llm_text("Which plot and how many hours?"), llm_text("And what time?"))
    agent.handle_message("s1", "F-07. I need water tomorrow")
    agent.handle_message("s1", "P-17, 3 hours")
    second_call_messages = llm.calls[1][0]
    texts = [m["content"] for m in second_call_messages if m["role"] in ("user", "assistant")]
    assert texts == ["F-07. I need water tomorrow", "Which plot and how many hours?", "P-17, 3 hours"]


def test_empty_message(seeded_db):
    agent, llm = make_agent()
    assert agent.handle_message("s1", "   ").response.reply == "Please type a message."
    assert llm.calls == []
