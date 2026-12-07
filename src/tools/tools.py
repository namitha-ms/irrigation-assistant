"""Tools the LLM can call, and the executor that runs them.

Tools:
    get_my_bookings      Read    lists the farmer's bookings for a period      (TODO)
    check_availability   Read    free slots on an outlet for a date and duration (TODO)
    book_slot            Change  books a slot for one of the farmer's plots
    reschedule_booking   Change  moves a booking to a new time                 (TODO)
    cancel_booking       Change  cancels a booking                             (TODO)
    request_approval     Change  records a request that goes over the quota    (TODO)

Rules for every tool:
    - the farmer must be identified first (state.farmer_id, set by the agent)
    - works only on the farmer's own plots and bookings
    - change tools never save anything themselves: they return
      AWAITING_CONFIRMATION with a PendingAction, which the agent stores in
      the dialogue state; confirm_pending() makes the change after the farmer says yes.
      The agent calls it directly when it detects a yes; it is not offered to the
      LLM as a tool, so only the farmer can approve a change
    - always returns an ActionResult, never raises
"""
from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta
from typing import Any, Callable

from allocation.allocation import AllocationEngine, BookingRejected, NotFound
from data import repository
from shared.models import ActionResult, DialogueState, PendingAction, RuleViolation, Status

log = logging.getLogger(__name__)

# JSON definitions of the tools, in the format Groq expects.
# Keep descriptions short: they are sent on every LLM call.
TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "book_slot",
            "description": "Check the rules for an irrigation slot on one of the farmer's plots "
                           "and prepare the booking. Call it as soon as plot, date, start time and "
                           "hours are known; it saves nothing until the farmer confirms afterwards.",
            "parameters": {
                "type": "object",
                "properties": {
                    "plot_id": {"type": "string", "description": "Plot ID, e.g. P-17"},
                    "date": {"type": "string", "description": "YYYY-MM-DD"},
                    "start_time": {"type": "string", "description": "HH:MM, 24-hour"},
                    "hours": {"type": "number", "description": "Length in hours, e.g. 4 or 2.5"},
                },
                "required": ["plot_id", "date", "start_time", "hours"],
            },
        },
    },
    # TODO: get_my_bookings, check_availability, reschedule_booking,
    # cancel_booking, request_approval (same format)
]

UNAVAILABLE = "The booking service is not available right now. Nothing was booked. Please try again shortly."

class ToolArgumentError(ValueError):
    """The LLM sent missing or badly formatted arguments."""

def _fmt_slot(start: datetime, end: datetime) -> str:
    """'Tue 8 Dec, 06:00–10:00'"""
    return f"{start:%a} {start.day} {start:%b}, {start:%H:%M}–{end:%H:%M}"

class ToolExecutor:
    def __init__(self, engine: AllocationEngine) -> None:
        self.engine = engine
        self._handlers: dict[str, Callable[[dict[str, Any], DialogueState], ActionResult]] = {
            "get_my_bookings": self._get_my_bookings,
            "check_availability": self._check_availability,
            "book_slot": self._book_slot,
            "reschedule_booking": self._reschedule_booking,
            "cancel_booking": self._cancel_booking,
            "request_approval": self._request_approval,
        }

    def schemas(self) -> list[dict[str, Any]]:
        return TOOL_SCHEMAS

    # ------------------------------------------------------------------
    # Entry points used by the agent
    # ------------------------------------------------------------------

    def execute(self, name: str, args: dict[str, Any], state: DialogueState) -> ActionResult:
        """Validate, scope-check and run one tool call from the LLM."""
        handler = self._handlers.get(name)
        if handler is None:
            return ActionResult(Status.FAILED, f"Unknown tool '{name}'.")
        if not state.farmer_id:
            return ActionResult(Status.FAILED, "The farmer has not been identified yet. "
                                               "Ask for their farmer ID (for example F-07).")
        try:
            return handler(args or {}, state)
        except ToolArgumentError as error:
            return ActionResult(Status.FAILED, str(error))
        except NotImplementedError:
            return ActionResult(Status.FAILED, f"The action '{name}' is not available yet.")
        except Exception:                       # database or other unexpected error
            log.exception("Tool %s failed", name)
            return ActionResult(Status.FAILED, UNAVAILABLE)

    # Not part of tools. Is invoked directly by the agent
    def confirm_pending(self, state: DialogueState) -> ActionResult:
        """Run exactly the action held in state.pending (after the farmer says yes).
        The agent clears state.pending afterwards, whatever the result."""
        pending = state.pending
        if pending is None:
            return ActionResult(Status.FAILED, "There is nothing waiting for confirmation.")
        try:
            if pending.tool_name == "book_slot":
                return self._confirm_book_slot(pending)
            return ActionResult(Status.FAILED, f"Confirming '{pending.tool_name}' is not available yet.")
        except Exception:
            log.exception("Confirming %s failed", pending.tool_name)
            return ActionResult(Status.FAILED, UNAVAILABLE)

    # ------------------------------------------------------------------
    # book_slot
    # ------------------------------------------------------------------
    def _book_slot(self, args: dict[str, Any], state: DialogueState) -> ActionResult:
        parsed_args = self._validate_args("book_slot", args)
        plot = self._check_ownership(state.farmer_id, parsed_args["plot_id"])
        if isinstance(plot, ActionResult):
            return plot
        start = datetime.combine(parsed_args["date"], parsed_args["start_time"])
        end = start + timedelta(hours=parsed_args["hours"])
        slot = _fmt_slot(start, end)
        data = {"plot_id": parsed_args["plot_id"], "outlet_id": plot["outlet_id"],
                "start": repository.to_db_time(start), "end": repository.to_db_time(end),
                "hours": parsed_args["hours"]}

        violations = self.engine.check_booking(parsed_args["plot_id"], start, end)
        if violations:
            return self._rejected(f"Plot {parsed_args['plot_id']} cannot be booked for {slot}", violations,
                                  data, plot["outlet_id"], start, parsed_args["hours"], parsed_args["plot_id"])

        pending = PendingAction(
            tool_name="book_slot",
            args={"plot_id": parsed_args["plot_id"], "start": data["start"], "end": data["end"]},
            summary=f"book plot {parsed_args['plot_id']} on outlet {plot['outlet_id']} for {slot}",
        )
        return ActionResult(Status.AWAITING_CONFIRMATION,
                            f"All rules pass. Ask the farmer to confirm: {pending.summary}?",
                            data, pending=pending)

    def _confirm_book_slot(self, pending: PendingAction) -> ActionResult:
        start = repository.from_db_time(pending.args["start"])
        end = repository.from_db_time(pending.args["end"])
        plot_id = pending.args["plot_id"]
        try:
            booking = self.engine.create_booking(plot_id, start, end)   # re-checks every rule
        except BookingRejected as error:                                  # e.g. slot taken meanwhile
            return ActionResult(Status.FAILED, "Not booked: " + self._describe(error.violations),
                                {"violations": [violation.__dict__ for violation in error.violations]})
        except NotFound as error:
            return ActionResult(Status.FAILED, f"Not booked: {error}")
        remaining = self.engine.quota_remaining(plot_id)
        limit = self.engine.quota_limit(plot_id)
        return ActionResult(
            Status.SUCCESS,
            f"Booked {booking.booking_id}: plot {plot_id}, outlet {booking.outlet_id}, "
            f"{_fmt_slot(booking.start, booking.end)}. {remaining:g} of {limit:g} quota hours remain.",
            {"booking_id": booking.booking_id, "plot_id": plot_id, "outlet_id": booking.outlet_id,
             "start": repository.to_db_time(booking.start), "end": repository.to_db_time(booking.end),
             "quota_remaining": remaining, "quota_limit": limit},
            simulated=["SMS confirmation"],
        )

    # ------------------------------------------------------------------
    # Other tools (TODO)
    # ------------------------------------------------------------------

    def _get_my_bookings(self, args: dict[str, Any], state: DialogueState) -> ActionResult:
        raise NotImplementedError

    def _check_availability(self, args: dict[str, Any], state: DialogueState) -> ActionResult:
        raise NotImplementedError

    def _reschedule_booking(self, args: dict[str, Any], state: DialogueState) -> ActionResult:
        raise NotImplementedError

    def _cancel_booking(self, args: dict[str, Any], state: DialogueState) -> ActionResult:
        raise NotImplementedError

    def _request_approval(self, args: dict[str, Any], state: DialogueState) -> ActionResult:
        raise NotImplementedError

    # ------------------------------------------------------------------
    # Checks and helpers
    # ------------------------------------------------------------------

    def _validate_args(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Check the arguments and convert them to Python types.
        Raises ToolArgumentError listing every problem."""
        problems: list[str] = []
        out: dict[str, Any] = {}
        if name == "book_slot":
            plot_id = str(args.get("plot_id", "")).strip().upper()
            if not plot_id:
                problems.append("plot_id is missing")
            out["plot_id"] = plot_id
            try:
                out["date"] = date.fromisoformat(str(args.get("date", "")).strip())
            except ValueError:
                problems.append("date must be YYYY-MM-DD")
            try:
                out["start_time"] = time.fromisoformat(str(args.get("start_time", "")).strip())
            except ValueError:
                problems.append("start_time must be HH:MM")
            try:
                out["hours"] = float(args.get("hours"))
                if out["hours"] <= 0:
                    problems.append("hours must be more than 0")
            except (TypeError, ValueError):
                problems.append("hours must be a number")
        if problems:
            raise ToolArgumentError(f"Invalid arguments for {name}: " + "; ".join(problems))
        return out

    def _check_ownership(self, farmer_id: str, plot_id: str) -> dict | ActionResult:
        """Return the plot if it belongs to the farmer, otherwise a FAILED result."""
        plot = repository.get_plot(plot_id)
        if plot is None or plot["farmer_id"] != farmer_id:
            plots = [plot["plot_id"] for plot in repository.list_plots_for_farmer(farmer_id)]
            return ActionResult(Status.FAILED,
                                f"Plot {plot_id} is not registered to {farmer_id}. "
                                f"Their plots: {', '.join(plots) or 'none'}.",
                                {"farmer_plots": plots})
        return plot

    def _rejected(self, intro: str, violations: list[RuleViolation], data: dict[str, Any],
                  outlet_id: str, start: datetime, hours: float, plot_id: str) -> ActionResult:
        """FAILED result with every broken rule, plus help for the farmer:
        free alternatives for capacity/overlap problems (FR-08), hours left for quota."""
        rules = {violation.rule for violation in violations}
        data = dict(data, violations=[violation.__dict__ for violation in violations])
        if rules & {"R1", "R4"} and "R2" not in rules:
            slots = self.engine.find_free_slots(outlet_id, start.date(), hours, days=2, plot_id=plot_id)
            data["alternatives"] = [_fmt_slot(slot.start, slot.end) for slot in slots]
        if "R3" in rules:
            data["quota_remaining"] = self.engine.quota_remaining(plot_id)
        return ActionResult(Status.FAILED, f"{intro}: {self._describe(violations)}", data)

    @staticmethod
    def _describe(violations: list[RuleViolation]) -> str:
        return "; ".join(f"{violation.message} ({violation.rule})" for violation in violations)
