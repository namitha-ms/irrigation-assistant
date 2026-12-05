"""Shared data classes used by all modules.

These classes are the contracts between modules (see the class diagram in the
design document, section 8.3). Change them only after agreeing with the team.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class Status(str, Enum):
    """Result of an action. The first four are shown to the farmer."""

    SUCCESS = "SUCCESS"
    SIMULATED = "SIMULATED"
    FAILED = "FAILED"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    # Internal only: a change is held until the farmer says yes.
    AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"


@dataclass
class PendingAction:
    """A change tool call held until the farmer confirms it."""

    tool_name: str
    args: dict[str, Any]
    summary: str


@dataclass
class ActionResult:
    """Returned by every tool. The result label shown to the farmer comes from here."""

    status: Status
    message: str
    data: dict[str, Any] = field(default_factory=dict)
    pending: PendingAction | None = None
    simulated: list[str] = field(default_factory=list)  # e.g. ["SMS confirmation"]

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["status"] = self.status.value
        return d


@dataclass
class RuleViolation:
    rule: str  # "R1" ... "R5"
    message: str


@dataclass
class Slot:
    outlet_id: str
    start: datetime
    end: datetime


@dataclass
class Booking:
    booking_id: str
    plot_id: str
    outlet_id: str
    start: datetime
    end: datetime
    status: str  # "active" or "cancelled"


@dataclass
class ApprovalRequest:
    request_id: str
    plot_id: str
    start: datetime
    end: datetime
    reason: str
    status: str  # "pending" in Phase I


@dataclass
class FarmerProfile:
    farmer_id: str
    name: str
    plots: list[dict[str, Any]]  # plot_id, area_ha, outlet_id
    quota_hours: float
    quota_used: float
    upcoming: list[Booking] = field(default_factory=list)
    usual_slot: dict[str, Any] | None = None  # e.g. {"start": "06:00", "hours": 4}


@dataclass
class DialogueState:
    farmer_id: str | None = None
    known_details: dict[str, Any] = field(default_factory=dict)
    booking_in_focus: str | None = None
    pending: PendingAction | None = None
    last_result: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "DialogueState":
        pending = d.get("pending")
        return cls(
            farmer_id=d.get("farmer_id"),
            known_details=d.get("known_details", {}),
            booking_in_focus=d.get("booking_in_focus"),
            pending=PendingAction(**pending) if pending else None,
            last_result=d.get("last_result"),
        )


@dataclass
class SessionMemory:
    session_id: str
    state: DialogueState
    recent_messages: list[dict[str, str]] = field(default_factory=list)  # {"role", "content"}


# ---------- API request and response (Pydantic) ----------

class ChatRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)
    message: str = Field(min_length=1, max_length=1000)


class ChatResponse(BaseModel):
    session_id: str
    reply: str
    status: Status | None = None  # None for questions and clarifications
