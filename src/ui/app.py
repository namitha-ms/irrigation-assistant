"""Streamlit chat page. Shows the conversation; holds no booking logic.

Run from the src/ folder:
    streamlit run ui/app.py
"""
from __future__ import annotations


def send_message(text: str) -> dict:
    """POST the message and session ID to {API_URL}/chat and return the JSON reply.

    If the backend cannot be reached, return a FAILED reply saying nothing was booked.
    """
    raise NotImplementedError


def render_history() -> None:
    """Show past messages from st.session_state."""
    raise NotImplementedError


def render_status(status: str | None) -> None:
    """Show the result label (SUCCESS, SIMULATED, FAILED, PENDING_APPROVAL)."""
    raise NotImplementedError


def operator_panel() -> None:
    """Read-only list of pending approval requests from GET /approvals."""
    raise NotImplementedError


def main() -> None:
    """Page layout: title, chat history, chat input, operator panel in the sidebar."""
    raise NotImplementedError


if __name__ == "__main__":
    main()
