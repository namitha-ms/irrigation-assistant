"""Tests for api/api.py using FastAPI's TestClient and a scripted FakeLLM (no Groq calls).

The engine's clock is fixed at Monday 7 Dec 2026, 08:00. F-07 (Farmer 07) owns P-17 on D2-O3.
"""
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from agent.agent import Agent
from allocation.allocation import AllocationEngine
from api import api
from conftest import FakeLLM, llm_text, llm_tool
from data import db
from data import repository as repo
from memory.memory import MemoryManager
from tools.tools import ToolExecutor

NOW = datetime(2026, 12, 7, 8, 0)
BOOK_ARGS = {"plot_id": "P-17", "date": "2026-12-08", "start_time": "06:00", "hours": 4}
QUESTION = "Shall I book plot P-17 on outlet D2-O3 for Tue 8 Dec, 06:00-10:00?"


@pytest.fixture
def client_with(seeded_db):
    """Returns a function that builds a TestClient whose agent uses the given scripted LLM replies."""
    clients = []

    def build(*responses):
        engine = AllocationEngine(clock=lambda: NOW)
        agent = Agent(FakeLLM(*responses), MemoryManager(engine=engine), ToolExecutor(engine))
        api.app.dependency_overrides[api.get_agent] = lambda: agent
        client = TestClient(api.app, raise_server_exceptions=False)
        client.__enter__()                      # runs the startup code (init_db)
        clients.append(client)
        return client

    yield build
    for client in clients:
        client.__exit__(None, None, None)
    api.app.dependency_overrides.clear()


def audit_rows():
    with db.connection() as conn:
        return conn.execute("SELECT * FROM audit_log ORDER BY id").fetchall()


def test_health(client_with):
    assert client_with().get("/health").json() == {"status": "ok"}


def test_uc1_through_the_api(client_with):
    client = client_with(llm_tool("book_slot", BOOK_ARGS), llm_text(QUESTION))

    first = client.post("/chat", json={"session_id": "s1", "message": "I'm F-07. Book 4 hours for P-17 on Tuesday from 6 am"})
    assert first.status_code == 200
    assert first.json() == {"session_id": "s1", "reply": QUESTION, "status": None}

    second = client.post("/chat", json={"session_id": "s1", "message": "yes"})
    assert second.json()["status"] == "SUCCESS"
    assert "Booked B-0001" in second.json()["reply"]
    assert repo.get_booking("B-0001") is not None

    rows = audit_rows()
    assert [(r["status"], r["tokens_used"]) for r in rows] == [(None, 250), ("SUCCESS", 0)]
    assert "book_slot" in rows[0]["tools_json"]


@pytest.mark.parametrize("body", [
    {"session_id": "s1", "message": ""},            # empty message
    {"session_id": "s1", "message": "x" * 1001},    # too long
    {"message": "hello"},                           # no session ID
])
def test_invalid_requests_get_a_failed_reply(client_with, body):
    response = client_with().post("/chat", json=body)
    assert response.status_code == 422
    assert response.json()["status"] == "FAILED"
    assert "could not read that message" in response.json()["reply"]


def test_audit_problem_does_not_stop_the_reply(client_with, monkeypatch):
    client = client_with(llm_text("Hello! How can I help with your water booking?"))
    monkeypatch.setattr(api.audit, "log_turn", lambda *args: 1 / 0)
    response = client.post("/chat", json={"session_id": "s1", "message": "hello"})
    assert response.status_code == 200
    assert response.json()["reply"].startswith("Hello!")


def test_unexpected_error_returns_failed_json(client_with):
    client = client_with()

    class BrokenAgent:
        def handle_message(self, session_id, text):
            raise RuntimeError("boom")

    api.app.dependency_overrides[api.get_agent] = lambda: BrokenAgent()
    response = client.post("/chat", json={"session_id": "s1", "message": "hello"})
    assert response.status_code == 500
    assert response.json()["status"] == "FAILED"
    assert "Nothing was booked" in response.json()["reply"]


def test_approvals_list(client_with):
    client = client_with()
    assert client.get("/approvals").json() == []
    repo.insert_approval_request("P-17", datetime(2026, 12, 11, 6, 0), datetime(2026, 12, 11, 10, 0), "over quota")
    assert client.get("/approvals").json() == [
        {"request_id": "R-0001", "plot_id": "P-17", "start": "2026-12-11T06:00",
         "end": "2026-12-11T10:00", "reason": "over quota", "status": "pending"}]
