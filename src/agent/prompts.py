"""System prompt, context text and reply templates.

Keep SYSTEM_PROMPT identical on every call and placed first, so Groq can
cache it (cached tokens do not count towards the rate limits).
"""
from __future__ import annotations

from datetime import date

from shared.models import DialogueState, FarmerProfile, Status

# TODO: write the system prompt. It should cover the assistant's role,
# when to ask for missing details, declining unrelated requests,
# using tools for every booking action, and never claiming a result itself.
SYSTEM_PROMPT = """TODO"""

# Fixed replies, filled in with values from the ActionResult.
REPLY_TEMPLATES: dict[Status, str] = {
    # Status.SUCCESS: "...",
    # Status.FAILED: "...",
    # Status.PENDING_APPROVAL: "...",
}


def build_context(profile: FarmerProfile | None, state: DialogueState, today: date) -> str:
    """Short text with today's date, the farmer profile and the dialogue state."""
    raise NotImplementedError
