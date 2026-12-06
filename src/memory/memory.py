"""Session memory and farmer profile.

    Recent chat       last 6 messages of the session      (session table)
    Dialogue state    farmer ID, details given so far,    (session table)
                      booking in focus, pending action,
                      last tool result
    Farmer profile    plots, quota, bookings, usual slot  (read fresh every turn)

No SQL here: reads and writes go through data.repository.
"""
from __future__ import annotations

import json
import logging
from collections import Counter
from datetime import datetime

from allocation.allocation import AllocationEngine
from data import repository
from shared.config import load_settings
from shared.models import DialogueState, FarmerProfile, SessionMemory

log = logging.getLogger(__name__)

# A start time and length must appear at least this often to count as "usual".
USUAL_SLOT_MIN_COUNT = 2

class MemoryManager:
    def __init__(self, engine: AllocationEngine | None = None, recent_limit: int | None = None) -> None:
        """engine: used for 'now' and the quota numbers (tests pass one with a fixed clock).
        recent_limit: messages to keep per session (default: RECENT_MESSAGES setting, 6)."""
        self.engine = engine or AllocationEngine()
        self.recent_limit = recent_limit or load_settings().recent_messages

    # ------------------------------------------------------------------
    # Session memory
    # ------------------------------------------------------------------
    def load(self, session_id: str) -> SessionMemory:
        """Load the dialogue state and recent messages; new sessions start empty."""
        row = repository.load_session(session_id)
        if row is None:
            return SessionMemory(session_id, DialogueState(), [])
        try:
            state = DialogueState.from_dict(json.loads(row["state_json"]))
            messages = json.loads(row["messages_json"])
        except (ValueError, TypeError) as error:
            # Damaged session data should never stop the farmer from chatting.
            log.warning("Session %s could not be read (%s); starting fresh", session_id, error)
            return SessionMemory(session_id, DialogueState(), [])
        return SessionMemory(session_id, state, messages)

    def save(self, session_id: str, memory: SessionMemory) -> None:
        """Save the dialogue state and keep only the last messages.
        The agent must only set state.farmer_id to a registered farmer
        (the session table checks it against the farmer table)."""
        memory.recent_messages = memory.recent_messages[-self.recent_limit:]
        repository.save_session(
            session_id,
            memory.state.farmer_id,
            json.dumps(memory.state.to_dict(), default=str),
            json.dumps(memory.recent_messages, ensure_ascii=False),
        )

    def add_message(self, memory: SessionMemory, role: str, content: str) -> None:
        """Add a message ('user' or 'assistant') and drop the oldest beyond the limit."""
        memory.recent_messages.append({"role": role, "content": content})
        del memory.recent_messages[:-self.recent_limit]

    # ------------------------------------------------------------------
    # Farmer profile (long-term memory, read fresh every turn)
    # ------------------------------------------------------------------
    def get_farmer_profile(self, farmer_id: str) -> FarmerProfile | None:
        """Build the profile from the farmer, plot and booking tables.
        Returns None for an unknown farmer ID."""
        farmer = repository.get_farmer(farmer_id)
        if farmer is None:
            return None

        plots = []
        for plot in repository.list_plots_for_farmer(farmer_id):
            limit = self.engine.quota_limit(plot["plot_id"])
            used = self.engine.quota_used(plot["plot_id"])
            plots.append({
                "plot_id": plot["plot_id"],
                "area_ha": plot["area_ha"],
                "outlet_id": plot["outlet_id"],
                "quota_limit": limit,
                "quota_used": used,
                "quota_remaining": max(0.0, round(limit - used, 2)),
            })

        upcoming = repository.list_bookings_for_farmer(farmer_id, start=self.engine.now())
        return FarmerProfile(
            farmer_id=farmer["farmer_id"],
            name=farmer["name"],
            plots=plots,
            quota_hours=round(sum(p["quota_limit"] for p in plots), 2),
            quota_used=round(sum(p["quota_used"] for p in plots), 2),
            upcoming=upcoming,
            usual_slot=self.usual_slot(farmer_id),
        )

    def usual_slot(self, farmer_id: str) -> dict | None:
        """Most common plot, start time and length in the farmer's past bookings,
        e.g. {"plot_id": "P-17", "start": "06:00", "hours": 4.0, "times_booked": 3}.
        None until the same slot has been booked at least twice."""
        now = self.engine.now()
        past = [booking for booking in repository.list_bookings_for_farmer(farmer_id, end=now)
                if booking.start < now]
        counts = Counter(
            (booking.plot_id, booking.start.strftime("%H:%M"),
             round((booking.end - booking.start).total_seconds() / 3600, 2))
            for booking in past
        )
        if not counts:
            return None
        (plot_id, start, hours), times = counts.most_common(1)[0]
        if times < USUAL_SLOT_MIN_COUNT:
            return None
        return {"plot_id": plot_id, "start": start, "hours": hours, "times_booked": times}
