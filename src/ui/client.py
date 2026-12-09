"""HTTP calls from the chat page to the FastAPI backend.

No Streamlit code here, so these functions can be tested on their own.
"""
from __future__ import annotations

from typing import Any

import requests

TIMEOUT_SECONDS = 90  # one turn can make up to 4 LLM calls

BACKEND_DOWN_REPLY = ("Sorry, I cannot reach the booking service right now. "
                      "Nothing was booked. Please try again in a minute.")


def send_message(api_url: str, session_id: str, text: str) -> dict[str, Any]:
    """POST the message to {api_url}/chat and return the reply as a dict
    (session_id, reply, status).

    If the backend cannot be reached or sends something unexpected, return a FAILED
    reply saying nothing was booked."""
    try:
        response = requests.post(f"{api_url}/chat",
                                 json={"session_id": session_id, "message": text},
                                 timeout=TIMEOUT_SECONDS)
        body = response.json()  # error replies (422, 500) have the same shape as normal ones
    except (requests.RequestException, ValueError):
        return _failed(session_id)
    if not isinstance(body, dict) or "reply" not in body:
        return _failed(session_id)
    return body


def get_approvals(api_url: str) -> list[dict[str, Any]] | None:
    """Pending approval requests from GET {api_url}/approvals, or None if the backend
    cannot be reached."""
    try:
        response = requests.get(f"{api_url}/approvals", timeout=10)
        response.raise_for_status()
        return response.json()
    except (requests.RequestException, ValueError):
        return None


def _failed(session_id: str) -> dict[str, Any]:
    return {"session_id": session_id, "reply": BACKEND_DOWN_REPLY, "status": "FAILED"}
