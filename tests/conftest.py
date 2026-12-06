"""Shared test fixtures.

Every test that uses these gets its own temporary database file, so tests
never touch the real database and never affect each other.

FakeLLM stands in for the real LLM client: it returns scripted responses,
so normal tests never call Groq.
"""
import json

import pytest

from agent.llm import LLMError, LLMResponse, ToolCall
from data import db
from data.seed import seed


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    """An empty database with all tables created."""
    path = tmp_path / "test.db"
    monkeypatch.setenv("DB_PATH", str(path))
    db.init_db()
    return path


@pytest.fixture
def seeded_db(temp_db):
    """A database with the seed data (7 farmers; F-07 / P-17 on D2-O3, F-12 / P-30 on D2-O1)."""
    with db.transaction() as conn:
        seed(conn)
    return temp_db


# ---------------------------------------------------------------------------
# Fake LLM
# ---------------------------------------------------------------------------

def llm_text(content, tokens=100):
    """A scripted LLM reply with text only."""
    return LLMResponse(content=content, usage={"total_tokens": tokens}, model="fake")


def llm_tool(name, arguments, call_id="call_1", tokens=150):
    """A scripted LLM reply asking for one tool call."""
    return LLMResponse(content=None, tool_calls=[ToolCall(call_id, name, arguments, json.dumps(arguments))],
                       usage={"total_tokens": tokens}, model="fake")


class FakeLLM:
    """Returns the scripted responses in order. An exception in the list is raised instead.
    A call after the script runs out fails the test, which catches unexpected LLM calls."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []          # (messages, tools) for each call

    def chat(self, messages, tools=None):
        self.calls.append((list(messages), tools))
        if not self.responses:
            raise AssertionError("Unexpected LLM call: the script has no more responses")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response
