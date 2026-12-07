"""Live tests: these call Groq for real and use your tokens.

They are skipped by a normal `pytest` run. Run them on purpose with:
    pytest -m live
"""
import os

import pytest

from agent.llm import LLMClient
from agent.prompts import SYSTEM_PROMPT
from shared.config import load_settings
from tools.tools import TOOL_SCHEMAS

pytestmark = pytest.mark.live

CONTEXT = """Context (now: Mon 7 Dec 2026, 08:00, local time)
Farmer: F-07 (Farmer 07)
Plots:
- P-17: 4 ha on outlet D2-O3; quota 6 h this week, 0 h used, 6 h left
Upcoming bookings: none"""


@pytest.fixture
def llm():
    settings = load_settings()
    if not settings.groq_api_key or settings.groq_api_key.startswith("your-"):
        pytest.skip("GROQ_API_KEY is not set")
    return LLMClient(settings)


def ask(llm, text):
    messages = [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "system", "content": CONTEXT},
                {"role": "user", "content": text}]
    return llm.chat(messages, tools=TOOL_SCHEMAS)


def test_booking_request_becomes_a_book_slot_call(llm):
    response = ask(llm, "Book 4 hours for plot P-17 on Tuesday 8 December from 6 am.")
    assert response.tool_calls, f"expected a tool call, got: {response.content!r}"
    call = response.tool_calls[0]
    assert call.name == "book_slot"
    assert call.arguments["plot_id"].upper() == "P-17"
    assert call.arguments["date"] == "2026-12-08"
    assert call.arguments["start_time"] in ("06:00", "6:00")
    assert float(call.arguments["hours"]) == 4
    print("tokens:", response.usage)


def test_unclear_request_gets_a_question_not_a_booking(llm):
    response = ask(llm, "I need water.")
    assert not response.tool_calls
    assert "?" in (response.content or "")
    print("reply:", response.content, "| tokens:", response.usage)
