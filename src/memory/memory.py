"""Session memory and farmer profile.

    Recent chat       last 6 messages of the session      (session table)
    Dialogue state    farmer ID, details given so far,    (session table)
                      booking in focus, pending action,
                      last tool result
    Farmer profile    plots, quota, bookings, usual slot  (read fresh every turn)
"""
from __future__ import annotations

from data import repository
from data.db import connection, transaction
from shared.models import FarmerProfile, SessionMemory


class MemoryManager:
    def load(self, session_id: str) -> SessionMemory:
        """Load the dialogue state and recent messages; new sessions start empty."""
        raise NotImplementedError

    def save(self, session_id: str, memory: SessionMemory) -> None:
        """Save the dialogue state and keep only the last 6 messages."""
        raise NotImplementedError

    def get_farmer_profile(self, farmer_id: str) -> FarmerProfile:
        """Build the profile from the farmer, plot and booking tables."""
        raise NotImplementedError

    def usual_slot(self, farmer_id: str) -> dict | None:
        """Most common start time and duration in the farmer's past bookings."""
        raise NotImplementedError
