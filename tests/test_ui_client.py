"""Tests for ui/client.py (the chat page's calls to the backend).

The backend is FastAPI's TestClient with a scripted FakeLLM, so no server and no Groq
calls.
"""
from datetime import datetime

import pytest
import requests
from fastapi.testclient import TestClient

from agent.agent import Agent
from allocation.allocation import AllocationEngine
from api import api
from conftest import FakeLLM, llm_text, llm_tool
from data import repository as repo
from memory.memory import MemoryManager
from tools.tools import ToolExecutor
from ui import client

NOW = datetime(2026, 12, 7, 8, 0)
URL = "http://backend"
BOOK_ARGS = {"plot_id": "P-17", "date": "2026-12-08", "start_time": "06:00", "hours": 4}


@pytest.fixture
def backend(seeded_db, monkeypatch):
    """Sends client.py's requests to the FastAPI app. Returns a function that sets the LLM script."""
    test_client = TestClient(api.app, raise_server_exceptions=False)
    monkeypatch.setattr(client.requests, "post",
                        lambda url, json, timeout: test_client.post(url.removeprefix(URL), json=json))
    monkeypatch.setattr(client.requests, "get",
                        lambda url, timeout: test_client.get(url.removeprefix(URL)))

    def script(*responses):
        engine = AllocationEngine(clock=lambda: NOW)
        agent = Agent(FakeLLM(*responses), MemoryManager(engine=engine), ToolExecutor(engine))
        api.app.dependency_overrides[api.get_agent] = lambda: agent

    yield script
    api.app.dependency_overrides.clear()


def test_book_and_confirm(backend):
    backend(llm_tool("book_slot", BOOK_ARGS), llm_text("Shall I book plot P-17 for Tue 8 Dec, 06:00-10:00?"))
    first = client.send_message(URL, "s1", "I'm F-07. Book 4 hours for P-17 on Tuesday from 6 am")
    assert first["status"] is None and first["reply"].startswith("Shall I book")
    second = client.send_message(URL, "s1", "yes")
    assert second["status"] == "SUCCESS" and "B-0001" in second["reply"]


def test_invalid_message_shows_the_backend_reply(backend):
    backend()
    result = client.send_message(URL, "s1", "")
    assert result["status"] == "FAILED" and "could not read that message" in result["reply"]


def test_approvals(backend):
    backend()
    assert client.get_approvals(URL) == []
    repo.insert_approval_request("P-17", datetime(2026, 12, 11, 6, 0), datetime(2026, 12, 11, 10, 0),
                                 "over quota")
    assert [a["request_id"] for a in client.get_approvals(URL)] == ["R-0001"]


def test_backend_down(monkeypatch):
    def refuse(*args, **kwargs):
        raise requests.ConnectionError("connection refused")

    monkeypatch.setattr(client.requests, "post", refuse)
    monkeypatch.setattr(client.requests, "get", refuse)
    result = client.send_message(URL, "s1", "hello")
    assert result == {"session_id": "s1", "reply": client.BACKEND_DOWN_REPLY, "status": "FAILED"}
    assert "Nothing was booked" in result["reply"]
    assert client.get_approvals(URL) is None


def test_unexpected_reply_from_backend(monkeypatch):
    class NotJson:
        def json(self):
            raise ValueError("not JSON")

    monkeypatch.setattr(client.requests, "post", lambda *args, **kwargs: NotJson())
    assert client.send_message(URL, "s1", "hello")["status"] == "FAILED"
