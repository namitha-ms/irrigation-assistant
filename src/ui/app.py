"""Streamlit chat page. Shows the conversation; holds no booking logic.

Run from the src/ folder (with the API running):
    streamlit run ui/app.py
"""
from __future__ import annotations

import sys
import uuid
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1]
if str(SRC_DIR) not in sys.path:          # streamlit only adds src/ui, we need src
    sys.path.insert(0, str(SRC_DIR))

import streamlit as st                    # noqa: E402

from shared.config import load_settings  # noqa: E402
from ui import client                     # noqa: E402

STATUS_LABELS = {                          # status -> (colour, text shown under the reply)
    "SUCCESS": ("green", "SUCCESS"),
    "SIMULATED": ("blue", "SIMULATED"),
    "FAILED": ("red", "FAILED"),
    "PENDING_APPROVAL": ("orange", "PENDING APPROVAL"),
}
WELCOME = ("Hello! I can help you book, check, move or cancel your canal water slot. "
           "Please start by telling me your farmer ID, for example: I'm F-07.")
EXAMPLES = "Try: *I'm F-07. Book 4 hours for P-17 on Tuesday from 6 am*, then *yes*."

def start_new_session() -> None:
    st.session_state.session_id = uuid.uuid4().hex[:12]
    st.session_state.messages = []         # each: {"role", "content", "status"}

def send_message(text: str) -> dict:
    """Send the message with this browser session's ID and return the reply."""
    return client.send_message(st.session_state.api_url, st.session_state.session_id, text)

def render_status(status: str | None) -> None:
    """Show the result label under a reply. Questions and plain answers have no label."""
    if status in STATUS_LABELS:
        colour, text = STATUS_LABELS[status]
        st.markdown(f":{colour}[**{text}**]")

def render_history() -> None:
    """Show past messages from st.session_state."""
    with st.chat_message("assistant"):
        st.markdown(WELCOME)
    for message in st.session_state.messages:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])
            render_status(message.get("status"))

def operator_panel() -> None:
    """Read-only list of pending approval requests from GET /approvals."""
    st.subheader("Operator: pending approvals")
    st.button("Refresh")                  # any click reruns the page and fetches the list again
    approvals = client.get_approvals(st.session_state.api_url)
    if approvals is None:
        st.warning("Cannot reach the backend.")
    elif not approvals:
        st.caption("No pending requests.")
    else:
        st.dataframe(approvals, hide_index=True)

def main() -> None:
    """Page layout: title, chat history, chat input, operator panel in the sidebar."""
    st.set_page_config(page_title="Irrigation Assistant", page_icon="💧")
    if "session_id" not in st.session_state:
        st.session_state.api_url = load_settings().api_url
        start_new_session()

    with st.sidebar:
        if st.button("New conversation"):
            start_new_session()
        st.caption(f"Session: {st.session_state.session_id}")
        st.divider()
        operator_panel()

    st.title("💧 Irrigation Assistant")
    st.caption(EXAMPLES)
    render_history()

    text = st.chat_input("Type your message")
    if text:
        st.session_state.messages.append({"role": "user", "content": text, "status": None})
        with st.chat_message("user"):
            st.markdown(text)
        with st.chat_message("assistant"):
            with st.spinner("Checking..."):
                result = send_message(text)
            st.markdown(result["reply"])
            render_status(result.get("status"))
        st.session_state.messages.append(
            {"role": "assistant", "content": result["reply"], "status": result.get("status")})

main()          # streamlit runs this file from top to bottom on every interaction
