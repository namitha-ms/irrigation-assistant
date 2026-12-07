"""Tests for the Streamlit page, using Streamlit's AppTest (no browser, no backend).

Skipped if Streamlit is not installed.
"""
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from ui import client  # noqa: E402

APP = str(Path(__file__).resolve().parents[1] / "src" / "ui" / "app.py")


@pytest.fixture
def page(monkeypatch):
    monkeypatch.setattr(client, "get_approvals", lambda api_url: [])
    app = AppTest.from_file(APP, default_timeout=30)
    app.run()
    return app


def test_page_loads(page):
    assert not page.exception
    assert page.title[0].value == "💧 Irrigation Assistant"
    assert len(page.chat_message) == 1                     # the welcome message


def test_message_shows_reply_and_status(page, monkeypatch):
    sent = []

    def fake_send(api_url, session_id, text):
        sent.append((session_id, text))
        return {"session_id": session_id, "reply": "Booked B-0001.", "status": "SUCCESS"}

    monkeypatch.setattr(client, "send_message", fake_send)
    page.chat_input[0].set_value("yes").run()
    assert not page.exception
    assert sent == [(page.session_state["session_id"], "yes")]
    texts = [block.value for block in page.markdown]
    assert "yes" in texts and "Booked B-0001." in texts and ":green[**SUCCESS**]" in texts
