"""Tools the LLM can call, and the executor that runs them.

Tools:
    get_my_bookings      Read    lists the farmer's bookings for a period
    check_availability   Read    free slots on an outlet for a date and duration
    book_slot            Change  books a slot for one of the farmer's plots
    reschedule_booking   Change  moves a booking to a new time
    cancel_booking       Change  cancels a booking
    request_approval     Change  records a request that goes over the quota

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
            "name": "get_my_bookings",
            "description": "List the farmer's own bookings. Optional date range narrows the list; "
                           "without one, returns all active bookings in the current rotation week. "
                           "Use it when the farmer asks what they have booked, or before offering "
                           "to reschedule or cancel.",
            "parameters": {
                "type": "object",
                "properties": {
                    "from_date": {
    "type": ["string", "null"],
    "description": "YYYY-MM-DD, optional. Use null when no start date filter is needed."
},
"to_date": {
    "type": ["string", "null"],
    "description": "YYYY-MM-DD, optional (inclusive). Use null when no end date filter is needed."
},

                    "include_cancelled": {"type": "boolean",
                                          "description": "Include cancelled bookings. Default false."},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_availability",
            "description": "Find free slots on one of the farmer's outlets for a given date and "
                           "duration. Use it before book_slot when the farmer asks what is free, or "
                           "to suggest alternatives. It never books anything.",
            "parameters": {
                "type": "object",
                "properties": {
                    "plot_id": {"type": "string",
                                "description": "Plot ID to scope the search to the farmer's own outlet"},
                    "date": {"type": "string", "description": "YYYY-MM-DD"},
                    "hours": {"type": "number", "description": "Length of the slot in hours"},
                    "window": {"type": "array",
                               "items": {"type": "string"},
                               "description": "Optional [from, to] window as HH:MM, e.g. [\"12:00\", \"18:00\"]"},
                },
                "required": ["plot_id", "date", "hours"],
            },
        },
    },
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
    {
        "type": "function",
        "function": {
            "name": "reschedule_booking",
            "description": "Prepare to move one of the farmer's active bookings to a new date and "
                           "start time (same duration unless 'hours' is given). It saves nothing "
                           "until the farmer confirms afterwards.",
            "parameters": {
                "type": "object",
                "properties": {
                    "booking_id": {"type": "string", "description": "Booking ID, e.g. B-0001"},
                    "date": {"type": "string", "description": "New date, YYYY-MM-DD"},
                    "start_time": {"type": "string", "description": "New start time, HH:MM 24-hour"},
                    "hours": {"type": "number",
                              "description": "Optional new length in hours; defaults to the current length"},
                },
                "required": ["booking_id", "date", "start_time"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cancel_booking",
            "description": "Prepare to cancel one of the farmer's active bookings. It saves nothing "
                           "until the farmer confirms afterwards.",
            "parameters": {
                "type": "object",
                "properties": {
                    "booking_id": {"type": "string", "description": "Booking ID, e.g. B-0001"},
                },
                "required": ["booking_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "request_approval",
            "description": "Record a request for the operator when a booking is otherwise valid but "
                           "goes over the plot's weekly quota (rule R3). Only use it after book_slot "
                           "has failed with R3; every other rule must still pass. Nothing is booked "
                           "by this call; the operator decides in Phase II.",
            "parameters": {
                "type": "object",
                "properties": {
                    "plot_id": {"type": "string", "description": "Plot ID, e.g. P-17"},
                    "date": {"type": "string", "description": "YYYY-MM-DD"},
                    "start_time": {"type": "string", "description": "HH:MM, 24-hour"},
                    "hours": {"type": "number", "description": "Length in hours"},
                    "reason": {"type": "string",
                               "description": "Short reason the farmer gave for the extra water"},
                },
                "required": ["plot_id", "date", "start_time", "hours", "reason"],
            },
        },
    },
]

UNAVAILABLE = "The booking service is not available right now. Nothing was booked. Please try again shortly."

class ToolArgumentError(ValueError):
    """The LLM sent missing or badly formatted arguments."""

def _fmt_slot(start: datetime, end: datetime) -> str:
    """'Tue 8 Dec, 06:00–10:00'"""
    return f"{start:%a} {start.day} {start:%b}, {start:%H:%M}–{end:%H:%M}"


def _fmt_day_time(dt: datetime) -> str:
    return f"{dt:%a} {dt.day} {dt:%b}, {dt:%H:%M}"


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
            if pending.tool_name == "reschedule_booking":
                return self._confirm_reschedule(pending)
            if pending.tool_name == "cancel_booking":
                return self._confirm_cancel(pending)
            if pending.tool_name == "request_approval":
                return self._confirm_request_approval(pending)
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
    # get_my_bookings (Read)
    # ------------------------------------------------------------------
    def _get_my_bookings(self, args: dict[str, Any], state: DialogueState) -> ActionResult:
        parsed = self._validate_args("get_my_bookings", args)
        from_dt, to_dt = parsed["from_dt"], parsed["to_dt"]
        if from_dt is None and to_dt is None:
            from_dt, to_dt = self.engine.current_rotation()
            period_label = "this rotation week"
        else:
            period_label = self._period_label(from_dt, to_dt)

        bookings = repository.list_bookings_for_farmer(
            state.farmer_id, start=from_dt, end=to_dt,
            include_cancelled=parsed["include_cancelled"],
        )
        if not bookings:
            return ActionResult(Status.SUCCESS,
                                f"You have no bookings in {period_label}.",
                                {"bookings": [], "period": period_label})
        lines = [f"{b.booking_id}: plot {b.plot_id}, outlet {b.outlet_id}, "
                 f"{_fmt_slot(b.start, b.end)}"
                 + (f" [{b.status}]" if b.status != "active" else "")
                 for b in bookings]
        return ActionResult(
            Status.SUCCESS,
            f"Your bookings in {period_label}: " + "; ".join(lines),
            {"bookings": [{"booking_id": b.booking_id, "plot_id": b.plot_id,
                           "outlet_id": b.outlet_id,
                           "start": repository.to_db_time(b.start),
                           "end": repository.to_db_time(b.end),
                           "status": b.status} for b in bookings],
             "period": period_label},
        )

    # ------------------------------------------------------------------
    # check_availability (Read)
    # ------------------------------------------------------------------
    def _check_availability(self, args: dict[str, Any], state: DialogueState) -> ActionResult:
        parsed = self._validate_args("check_availability", args)
        plot = self._check_ownership(state.farmer_id, parsed["plot_id"])
        if isinstance(plot, ActionResult):
            return plot

        slots = self.engine.find_free_slots(
            plot["outlet_id"], parsed["date"], parsed["hours"],
            window=parsed["window"], limit=3, plot_id=parsed["plot_id"],
        )
        if not slots:
            return ActionResult(
                Status.SUCCESS,
                f"No free {parsed['hours']:g}-hour slots on outlet {plot['outlet_id']} "
                f"for {parsed['date']:%a %d %b}"
                + (f" between {parsed['window'][0]} and {parsed['window'][1]}" if parsed["window"] else "")
                + ".",
                {"slots": [], "plot_id": parsed["plot_id"], "outlet_id": plot["outlet_id"]},
            )
        return ActionResult(
            Status.SUCCESS,
            f"Free slots on outlet {plot['outlet_id']} for {parsed['date']:%a %d %b}: "
            + "; ".join(_fmt_slot(s.start, s.end) for s in slots),
            {"slots": [{"outlet_id": s.outlet_id,
                        "start": repository.to_db_time(s.start),
                        "end": repository.to_db_time(s.end)} for s in slots],
             "plot_id": parsed["plot_id"], "outlet_id": plot["outlet_id"]},
        )

    # ------------------------------------------------------------------
    # reschedule_booking (Change)
    # ------------------------------------------------------------------
    def _reschedule_booking(self, args: dict[str, Any], state: DialogueState) -> ActionResult:
        parsed = self._validate_args("reschedule_booking", args)
        booking = self._check_booking_ownership(state.farmer_id, parsed["booking_id"])
        if isinstance(booking, ActionResult):
            return booking
        current_hours = (booking.end - booking.start).total_seconds() / 3600
        hours = parsed["hours"] if parsed["hours"] is not None else current_hours
        new_start = datetime.combine(parsed["date"], parsed["start_time"])
        new_end = new_start + timedelta(hours=hours)
        slot = _fmt_slot(new_start, new_end)
        data = {"booking_id": booking.booking_id, "plot_id": booking.plot_id,
                "outlet_id": booking.outlet_id,
                "old_start": repository.to_db_time(booking.start),
                "old_end": repository.to_db_time(booking.end),
                "new_start": repository.to_db_time(new_start),
                "new_end": repository.to_db_time(new_end),
                "hours": hours}

        violations = [v for v in [self._check_change_window(booking)] if v]
        violations += self.engine.check_booking(booking.plot_id, new_start, new_end,
                                                exclude_id=booking.booking_id)
        if violations:
            return self._rejected(
                f"Booking {booking.booking_id} cannot be moved to {slot}", violations, data,
                booking.outlet_id, new_start, hours, booking.plot_id,
            )

        pending = PendingAction(
            tool_name="reschedule_booking",
            args={"booking_id": booking.booking_id,
                  "new_start": data["new_start"], "new_end": data["new_end"]},
            summary=f"move booking {booking.booking_id} to {slot}",
        )
        return ActionResult(Status.AWAITING_CONFIRMATION,
                            f"All rules pass. Ask the farmer to confirm: {pending.summary}?",
                            data, pending=pending)

    def _confirm_reschedule(self, pending: PendingAction) -> ActionResult:
        booking_id = pending.args["booking_id"]
        new_start = repository.from_db_time(pending.args["new_start"])
        new_end = repository.from_db_time(pending.args["new_end"])
        try:
            booking = self.engine.reschedule(booking_id, new_start, new_end)
        except BookingRejected as error:
            return ActionResult(Status.FAILED, "Not rescheduled: " + self._describe(error.violations),
                                {"violations": [v.__dict__ for v in error.violations]})
        except NotFound as error:
            return ActionResult(Status.FAILED, f"Not rescheduled: {error}")
        remaining = self.engine.quota_remaining(booking.plot_id)
        limit = self.engine.quota_limit(booking.plot_id)
        return ActionResult(
            Status.SUCCESS,
            f"Rescheduled {booking.booking_id}: plot {booking.plot_id}, outlet {booking.outlet_id}, "
            f"{_fmt_slot(booking.start, booking.end)}. {remaining:g} of {limit:g} quota hours remain.",
            {"booking_id": booking.booking_id, "plot_id": booking.plot_id,
             "outlet_id": booking.outlet_id,
             "start": repository.to_db_time(booking.start),
             "end": repository.to_db_time(booking.end),
             "quota_remaining": remaining, "quota_limit": limit},
            simulated=["SMS confirmation"],
        )

    # ------------------------------------------------------------------
    # cancel_booking (Change)
    # ------------------------------------------------------------------
    def _cancel_booking(self, args: dict[str, Any], state: DialogueState) -> ActionResult:
        parsed = self._validate_args("cancel_booking", args)
        booking = self._check_booking_ownership(state.farmer_id, parsed["booking_id"])
        if isinstance(booking, ActionResult):
            return booking

        violation = self._check_change_window(booking)
        if violation:
            data = {"booking_id": booking.booking_id,
                    "violations": [violation.__dict__]}
            return ActionResult(
                Status.FAILED,
                f"Booking {booking.booking_id} cannot be cancelled: "
                + self._describe([violation]),
                data,
            )

        pending = PendingAction(
            tool_name="cancel_booking",
            args={"booking_id": booking.booking_id},
            summary=f"cancel booking {booking.booking_id} ({_fmt_slot(booking.start, booking.end)})",
        )
        return ActionResult(
            Status.AWAITING_CONFIRMATION,
            f"Ask the farmer to confirm: {pending.summary}?",
            {"booking_id": booking.booking_id, "plot_id": booking.plot_id,
             "outlet_id": booking.outlet_id,
             "start": repository.to_db_time(booking.start),
             "end": repository.to_db_time(booking.end)},
            pending=pending,
        )

    def _confirm_cancel(self, pending: PendingAction) -> ActionResult:
        booking_id = pending.args["booking_id"]
        try:
            booking = self.engine.cancel(booking_id)
        except BookingRejected as error:
            return ActionResult(Status.FAILED, "Not cancelled: " + self._describe(error.violations),
                                {"violations": [v.__dict__ for v in error.violations]})
        except NotFound as error:
            return ActionResult(Status.FAILED, f"Not cancelled: {error}")
        remaining = self.engine.quota_remaining(booking.plot_id)
        limit = self.engine.quota_limit(booking.plot_id)
        return ActionResult(
            Status.SUCCESS,
            f"Cancelled {booking.booking_id} (plot {booking.plot_id}, "
            f"{_fmt_slot(booking.start, booking.end)}). "
            f"{remaining:g} of {limit:g} quota hours remain.",
            {"booking_id": booking.booking_id, "plot_id": booking.plot_id,
             "status": booking.status,
             "quota_remaining": remaining, "quota_limit": limit},
            simulated=["SMS confirmation"],
        )

    # ------------------------------------------------------------------
    # request_approval (Change, PENDING_APPROVAL)
    # ------------------------------------------------------------------
    def _request_approval(self, args: dict[str, Any], state: DialogueState) -> ActionResult:
        parsed = self._validate_args("request_approval", args)
        plot = self._check_ownership(state.farmer_id, parsed["plot_id"])
        if isinstance(plot, ActionResult):
            return plot
        start = datetime.combine(parsed["date"], parsed["start_time"])
        end = start + timedelta(hours=parsed["hours"])
        slot = _fmt_slot(start, end)

        # Every rule other than quota (R3) must still pass; otherwise the request
        # has no chance of being approved.
        all_violations = self.engine.check_booking(parsed["plot_id"], start, end)
        blocking = [v for v in all_violations if v.rule != "R3"]
        if blocking:
            data = {"plot_id": parsed["plot_id"], "start": repository.to_db_time(start),
                    "end": repository.to_db_time(end), "hours": parsed["hours"],
                    "violations": [v.__dict__ for v in blocking]}
            return self._rejected(
                f"Cannot submit an approval request for plot {parsed['plot_id']} at {slot}",
                blocking, data, plot["outlet_id"], start, parsed["hours"], parsed["plot_id"],
            )

        pending = PendingAction(
            tool_name="request_approval",
            args={"plot_id": parsed["plot_id"],
                  "start": repository.to_db_time(start),
                  "end": repository.to_db_time(end),
                  "reason": parsed["reason"]},
            summary=f"submit an over-quota approval request for plot {parsed['plot_id']} at {slot}",
        )
        return ActionResult(
            Status.AWAITING_CONFIRMATION,
            f"This goes over the quota. Ask the farmer to confirm: {pending.summary}?",
            {"plot_id": parsed["plot_id"],
             "start": repository.to_db_time(start),
             "end": repository.to_db_time(end),
             "hours": parsed["hours"], "reason": parsed["reason"]},
            pending=pending,
        )

    def _confirm_request_approval(self, pending: PendingAction) -> ActionResult:
        start = repository.from_db_time(pending.args["start"])
        end = repository.from_db_time(pending.args["end"])
        try:
            request = self.engine.create_approval_request(
                pending.args["plot_id"], start, end, pending.args["reason"],
            )
        except BookingRejected as error:
            return ActionResult(Status.FAILED,
                                "Approval request not submitted: " + self._describe(error.violations),
                                {"violations": [v.__dict__ for v in error.violations]})
        except NotFound as error:
            return ActionResult(Status.FAILED, f"Approval request not submitted: {error}")
        return ActionResult(
            Status.PENDING_APPROVAL,
            f"Approval request {request.request_id} recorded for plot {request.plot_id}, "
            f"{_fmt_slot(request.start, request.end)}. An operator will review it; "
            f"nothing is booked yet.",
            {"request_id": request.request_id, "plot_id": request.plot_id,
             "start": repository.to_db_time(request.start),
             "end": repository.to_db_time(request.end),
             "reason": request.reason, "status": request.status},
        )

    # ------------------------------------------------------------------
    # Checks and helpers
    # ------------------------------------------------------------------

    def _validate_args(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Check the arguments and convert them to Python types.
        Raises ToolArgumentError listing every problem."""
        problems: list[str] = []
        out: dict[str, Any] = {}
        if name == "book_slot":
            out["plot_id"] = self._parse_plot_id(args, problems)
            out["date"] = self._parse_date(args.get("date"), "date", problems)
            out["start_time"] = self._parse_time(args.get("start_time"), "start_time", problems)
            out["hours"] = self._parse_hours(args.get("hours"), problems)
        elif name == "reschedule_booking":
            out["booking_id"] = self._parse_booking_id(args, problems)
            out["date"] = self._parse_date(args.get("date"), "date", problems)
            out["start_time"] = self._parse_time(args.get("start_time"), "start_time", problems)
            raw_hours = args.get("hours")
            out["hours"] = self._parse_hours(raw_hours, problems) if raw_hours is not None else None
        elif name == "cancel_booking":
            out["booking_id"] = self._parse_booking_id(args, problems)
        elif name == "request_approval":
            out["plot_id"] = self._parse_plot_id(args, problems)
            out["date"] = self._parse_date(args.get("date"), "date", problems)
            out["start_time"] = self._parse_time(args.get("start_time"), "start_time", problems)
            out["hours"] = self._parse_hours(args.get("hours"), problems)
            reason = str(args.get("reason", "")).strip()
            if not reason:
                problems.append("reason is missing")
            out["reason"] = reason
        elif name == "get_my_bookings":
            out["from_dt"] = None
            out["to_dt"] = None
            if args.get("from_date"):
                parsed_from = self._parse_date(args.get("from_date"), "from_date", problems)
                if parsed_from is not None:
                    out["from_dt"] = datetime.combine(parsed_from, time(0, 0))
            if args.get("to_date"):
                parsed_to = self._parse_date(args.get("to_date"), "to_date", problems)
                if parsed_to is not None:
                    out["to_dt"] = datetime.combine(parsed_to + timedelta(days=1), time(0, 0))
            raw_inc = args.get("include_cancelled", False)
            if isinstance(raw_inc, str):
                raw_inc = raw_inc.strip().lower() in ("true", "yes", "y", "1")
            out["include_cancelled"] = bool(raw_inc)
        elif name == "check_availability":
            out["plot_id"] = self._parse_plot_id(args, problems)
            parsed_date = self._parse_date(args.get("date"), "date", problems)
            out["date"] = parsed_date and datetime.combine(parsed_date, time(0, 0)).date()
            out["hours"] = self._parse_hours(args.get("hours"), problems)
            window = args.get("window")
            out["window"] = None
            if window is not None:
                if not isinstance(window, (list, tuple)) or len(window) != 2:
                    problems.append("window must be [from, to] like [\"12:00\", \"18:00\"]")
                else:
                    try:
                        time.fromisoformat(str(window[0]))
                        time.fromisoformat(str(window[1]))
                        out["window"] = (str(window[0]), str(window[1]))
                    except ValueError:
                        problems.append("window times must be HH:MM")
        if problems:
            raise ToolArgumentError(f"Invalid arguments for {name}: " + "; ".join(problems))
        return out

    @staticmethod
    def _parse_plot_id(args: dict[str, Any], problems: list[str]) -> str:
        plot_id = str(args.get("plot_id", "")).strip().upper()
        if not plot_id:
            problems.append("plot_id is missing")
        return plot_id

    @staticmethod
    def _parse_booking_id(args: dict[str, Any], problems: list[str]) -> str:
        booking_id = str(args.get("booking_id", "")).strip().upper()
        if not booking_id:
            problems.append("booking_id is missing")
        return booking_id

    @staticmethod
    def _parse_date(raw: Any, field_name: str, problems: list[str]) -> date | None:
        try:
            return date.fromisoformat(str(raw).strip())
        except (TypeError, ValueError):
            problems.append(f"{field_name} must be YYYY-MM-DD")
            return None

    @staticmethod
    def _parse_time(raw: Any, field_name: str, problems: list[str]) -> time | None:
        try:
            return time.fromisoformat(str(raw).strip())
        except (TypeError, ValueError):
            problems.append(f"{field_name} must be HH:MM")
            return None

    @staticmethod
    def _parse_hours(raw: Any, problems: list[str]) -> float | None:
        try:
            value = float(raw)
            if value <= 0:
                problems.append("hours must be more than 0")
                return None
            return value
        except (TypeError, ValueError):
            problems.append("hours must be a number")
            return None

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

    def _check_change_window(self, booking) -> RuleViolation | None:
        """R5: a booking can only be changed or cancelled up to `change_deadline_hours`
        before its start time. The engine exposes this via its write operations, but
        we need the same check up-front before preparing a pending action."""
        settings = repository.get_settings()
        deadline_hours = float(settings.get("change_deadline_hours", "2"))
        deadline = booking.start - timedelta(hours=deadline_hours)
        if self.engine.now() > deadline:
            return RuleViolation(
                "R5",
                f"booking {booking.booking_id} starts at {_fmt_day_time(booking.start)}; "
                f"changes are allowed only until {_fmt_day_time(deadline)}",
            )
        return None

    def _check_booking_ownership(self, farmer_id: str, booking_id: str):
        """Return the active Booking if it belongs to the farmer, otherwise a FAILED result."""
        booking = repository.get_booking(booking_id)
        if booking is None:
            return ActionResult(Status.FAILED,
                                f"Booking {booking_id} does not exist.")
        if booking.status != "active":
            return ActionResult(Status.FAILED,
                                f"Booking {booking_id} is not active (status: {booking.status}).")
        plot = repository.get_plot(booking.plot_id)
        if plot is None or plot["farmer_id"] != farmer_id:
            return ActionResult(Status.FAILED,
                                f"Booking {booking_id} is not registered to {farmer_id}.")
        return booking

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

    @staticmethod
    def _period_label(from_dt: datetime | None, to_dt: datetime | None) -> str:
        if from_dt and to_dt:
            return f"{from_dt:%d %b %Y} to {(to_dt - timedelta(days=1)):%d %b %Y}"
        if from_dt:
            return f"from {from_dt:%d %b %Y}"
        return f"until {(to_dt - timedelta(days=1)):%d %b %Y}"
