"""Tools the LLM can call, and the executor that runs them.

Tools (see the design document, section 4):
    get_my_bookings      Read    lists the farmer's bookings for a period
    check_availability   Read    free slots on an outlet for a date and duration
    book_slot            Change  books a slot for one of the farmer's plots
    reschedule_booking   Change  moves a booking to a new time
    cancel_booking       Change  cancels a booking
    request_approval     Change  records a request that goes over the quota

Rules for every tool:
    - works only on the farmer's own plots and bookings (data scoping)
    - change tools return AWAITING_CONFIRMATION with a PendingAction first;
      the change is made only in confirm_pending() after the farmer says yes
    - always returns an ActionResult
"""
from __future__ import annotations

from typing import Any

from allocation.allocation import AllocationEngine
from shared.models import ActionResult, DialogueState

# JSON definitions of the six tools, in the format Groq expects.
# Keep descriptions short: they are sent on every LLM call.
TOOL_SCHEMAS: list[dict[str, Any]] = [
    # Example (complete the other five in the same format):
    # {
    #     "type": "function",
    #     "function": {
    #         "name": "check_availability",
    #         "description": "Find free slots on an outlet for a date and duration.",
    #         "parameters": {
    #             "type": "object",
    #             "properties": {
    #                 "outlet_id": {"type": "string"},
    #                 "date": {"type": "string", "description": "YYYY-MM-DD"},
    #                 "hours": {"type": "number"},
    #             },
    #             "required": ["outlet_id", "date", "hours"],
    #         },
    #     },
    # },
]


class ToolExecutor:
    def __init__(self, engine: AllocationEngine) -> None:
        self.engine = engine

    def schemas(self) -> list[dict[str, Any]]:
        return TOOL_SCHEMAS

    def execute(self, name: str, args: dict[str, Any], state: DialogueState) -> ActionResult:
        """Validate, scope-check and run one tool call from the LLM."""
        raise NotImplementedError

    def confirm_pending(self, state: DialogueState) -> ActionResult:
        """Run exactly the action held in state.pending (after the farmer says yes)."""
        raise NotImplementedError

    # ----- one handler per tool -----
    def _get_my_bookings(self, args: dict[str, Any], state: DialogueState) -> ActionResult:
        raise NotImplementedError

    def _check_availability(self, args: dict[str, Any], state: DialogueState) -> ActionResult:
        raise NotImplementedError

    def _book_slot(self, args: dict[str, Any], state: DialogueState) -> ActionResult:
        raise NotImplementedError

    def _reschedule_booking(self, args: dict[str, Any], state: DialogueState) -> ActionResult:
        raise NotImplementedError

    def _cancel_booking(self, args: dict[str, Any], state: DialogueState) -> ActionResult:
        raise NotImplementedError

    def _request_approval(self, args: dict[str, Any], state: DialogueState) -> ActionResult:
        raise NotImplementedError

    # ----- checks -----
    def _validate_args(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Check types and convert dates and times to a standard format."""
        raise NotImplementedError

    def _check_ownership(self, farmer_id: str, args: dict[str, Any]) -> None:
        """Raise an error if the plot or booking does not belong to the farmer."""
        raise NotImplementedError
