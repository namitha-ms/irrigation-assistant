"""Allocation engine: rules and booking operations.

Rules:
    R1 capacity      every 30-minute slot stays within the distributary capacity
    R2 timing        1-6 hours, on 30-minute boundaries, inside the current
                     rotation week, not in the past
    R3 quota         hours per rotation <= area_ha * quota_rate
    R4 overlap       no overlap on the same outlet or for the same plot
    R5 change window reschedule/cancel only up to 2 hours before the start

The rotation week runs from Monday 06:00 for `rotation_days` days.
All times are local canal time (Asia/Kolkata), without a time zone attached.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Callable
from zoneinfo import ZoneInfo

from data import repository
from data.db import connection, transaction
from shared.models import ApprovalRequest, Booking, RuleViolation, Slot

LOCAL_TZ = ZoneInfo("Asia/Kolkata")
SLOT = timedelta(minutes=30)
MIN_BOOKING = timedelta(hours=1)
ROTATION_START_WEEKDAY = 0          # Monday
ROTATION_START_TIME = time(6, 0)    # 06:00

class AllocationError(Exception):
    """Base class for errors raised by the allocation engine."""

class NotFound(AllocationError):
    """An unknown plot, outlet or booking."""

class BookingRejected(AllocationError):
    """One or more rules failed. `violations` lists them all."""
    def __init__(self, violations: list[RuleViolation]):
        self.violations = violations
        super().__init__("; ".join(f"{v.rule}: {v.message}" for v in violations))

@dataclass(frozen=True)
class Rules:
    """Rule values from the setting table."""
    max_booking_hours: float
    quota_rate: float
    change_deadline_hours: float
    rotation_days: int

    @classmethod
    def load(cls, conn: sqlite3.Connection) -> "Rules":
        s = repository.get_settings(conn=conn)
        return cls(
            max_booking_hours=float(s["max_booking_hours"]),
            quota_rate=float(s["quota_rate"]),
            change_deadline_hours=float(s["change_deadline_hours"]),
            rotation_days=int(s["rotation_days"]),
        )

def _local_now() -> datetime:
    """Current local time, to the minute, without a time zone attached."""
    return datetime.now(LOCAL_TZ).replace(tzinfo=None, second=0, microsecond=0)

def _hours(start: datetime, end: datetime) -> float:
    return (end - start).total_seconds() / 3600

def _fmt(dt: datetime) -> str:
    return dt.strftime("%a %d %b %H:%M")

class AllocationEngine:
    def __init__(self, clock: Callable[[], datetime] | None = None) -> None:
        """clock: returns 'now' as local time; tests pass a fixed time."""
        self._clock = clock or _local_now

    def now(self) -> datetime:
        return self._clock()

    # ------------------------------------------------------------------
    # Rotation and quota
    # ------------------------------------------------------------------
    def current_rotation(self) -> tuple[datetime, datetime]:
        """Start and end of the rotation week that contains 'now'."""
        with connection() as conn:
            return self._current_rotation(conn)

    def quota_limit(self, plot_id: str) -> float:
        """Hours the plot may book per rotation: area_ha * quota_rate."""
        with connection() as conn:
            return self._quota_limit(conn, plot_id)

    def quota_used(self, plot_id: str) -> float:
        """Hours booked by the plot in the current rotation."""
        with connection() as conn:
            return self._quota_used(conn, plot_id)

    def quota_remaining(self, plot_id: str) -> float:
        """Quota hours the plot still has this rotation."""
        with connection() as conn:
            return max(0.0, round(self._quota_limit(conn, plot_id) - self._quota_used(conn, plot_id), 2))

    # ------------------------------------------------------------------
    # Checking a booking (public, read-only)
    # ------------------------------------------------------------------

    def check_booking(self, plot_id: str, start: datetime, end: datetime,
                      exclude_id: str | None = None) -> list[RuleViolation]:
        """Read-only check, used before asking the farmer to confirm."""
        with connection() as conn:
            return self._validate(conn, plot_id, start, end, exclude_id)

    # ------------------------------------------------------------------
    # Rule checks (private: each runs on the caller's connection, so the
    # checks and the save in a write method share one transaction)
    # ------------------------------------------------------------------
    def _validate(self, conn: sqlite3.Connection, plot_id: str, start: datetime,
                  end: datetime, exclude_id: str | None = None) -> list[RuleViolation]:
        """Check rules. Returns every failed rule (empty list = allowed).
        exclude_id: a booking to ignore, used when rescheduling it.
        Raises NotFound for an unknown plot.
        """
        plot = self._get_plot(conn, plot_id)
        checks = [
            self._check_timing(conn, start, end),
            self._check_overlap(conn, plot_id, plot["outlet_id"], start, end, exclude_id),
            self._check_capacity(conn, plot["outlet_id"], start, end, exclude_id),
            self._check_quota(conn, plot_id, _hours(start, end), exclude_id),
        ]
        return [v for v in checks if v is not None]

    def _check_timing(self, conn: sqlite3.Connection, start: datetime,
                      end: datetime) -> RuleViolation | None:
        """length, 30-minute boundaries, inside the rotation week, not in the past."""
        rules = Rules.load(conn)
        problems = []
        if end <= start:
            problems.append("the end time must be after the start time")
        else:
            length = end - start
            if length < MIN_BOOKING or length > timedelta(hours=rules.max_booking_hours):
                problems.append(f"a booking must be 1 to {rules.max_booking_hours:g} hours long")
        if (
    start.minute not in (0, 30)
    or end.minute not in (0, 30)
    or start.second
    or end.second
    or start.microsecond
    or end.microsecond
):
            problems.append("bookings start and end on the hour or half hour")
        if start < self.now():
            problems.append("that time has already passed")
        rot_start, rot_end = self._current_rotation(conn)
        if start < rot_start or end > rot_end:
            problems.append(f"bookings must fall within this week's rotation "
                            f"({_fmt(rot_start)} to {_fmt(rot_end)})")
        return RuleViolation("R2", "; ".join(problems)) if problems else None

    def _check_overlap(self, conn: sqlite3.Connection, plot_id: str, outlet_id: str,
                       start: datetime, end: datetime,
                       exclude_id: str | None = None) -> RuleViolation | None:
        """no double booking on the outlet or for the plot."""
        clashes = repository.list_active_bookings_for_outlet(outlet_id, start, end, exclude_id, conn=conn)
        clashes += [b for b in repository.list_active_bookings_for_plot(plot_id, start, end, exclude_id, conn=conn)
                    if b.booking_id not in {c.booking_id for c in clashes}]
        if not clashes:
            return None
        first = clashes[0]
        return RuleViolation(
            "R4", f"it overlaps booking {first.booking_id} "
                  f"({_fmt(first.start)} to {first.end:%H:%M}) on outlet {first.outlet_id}")

    def _check_capacity(self, conn: sqlite3.Connection, outlet_id: str, start: datetime,
                        end: datetime, exclude_id: str | None = None) -> RuleViolation | None:
        """in every 30-minute slot, the total flow on the distributary stays within capacity."""
        outlet = repository.get_outlet(outlet_id, conn=conn)
        if outlet is None:
            raise NotFound(f"Unknown outlet {outlet_id}")
        running = repository.list_active_bookings_on_channel(
            outlet["channel_id"], start, end, exclude_id, conn=conn)
        slot_start = start
        while slot_start < end:
            slot_end = min(slot_start + SLOT, end)
            load = outlet["flow_cusecs"] + sum(
                flow for b, flow in running if b.start < slot_end and b.end > slot_start)
            if load > outlet["capacity_cusecs"]:
                return RuleViolation(
                    "R1", f"distributary {outlet['channel_id']} is full at {_fmt(slot_start)} "
                          f"({load:g} of {outlet['capacity_cusecs']:g} cusecs needed)")
            slot_start = slot_end
        return None

    def _check_quota(self, conn: sqlite3.Connection, plot_id: str, hours: float,
                     exclude_id: str | None = None) -> RuleViolation | None:
        """hours this rotation, including this booking, stay within the plot's quota."""
        limit = self._quota_limit(conn, plot_id)
        used = self._quota_used(conn, plot_id, exclude_id)
        if used + hours <= limit + 1e-9:
            return None
        remaining = max(0.0, limit - used)
        return RuleViolation(
            "R3", f"plot {plot_id} has {remaining:g} of its {limit:g} quota hours left this week")

    def _check_change_window(self, conn: sqlite3.Connection,
                             booking_id: str) -> RuleViolation | None:
        """a booking can be changed or cancelled only up to the deadline before it starts."""
        booking = self._get_active_booking(conn, booking_id)
        deadline = booking.start - timedelta(hours=Rules.load(conn).change_deadline_hours)
        if self.now() > deadline:
            return RuleViolation(
                "R5", f"booking {booking_id} starts at {_fmt(booking.start)}; changes are allowed "
                      f"only until {_fmt(deadline)}")
        return None

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    def find_free_slots(self, outlet_id: str, day: date, hours: float,
                        window: tuple[str, str] | None = None, limit: int = 3,
                        days: int = 1, plot_id: str | None = None) -> list[Slot]:
        """Up to `limit` non-overlapping free slots of `hours` on the outlet.

        Searches `days` days starting at `day`, optionally only between the
        times in `window`, e.g. ("12:00", "18:00") for an afternoon.
        With plot_id, slots must also pass the plot's own checks (R3, R4).
        """
        length = timedelta(hours=hours)
        found: list[Slot] = []
        with connection() as conn:
            for offset in range(days):
                current_day = day + timedelta(days=offset)
                if window:
                    t_from, t_to = (time.fromisoformat(w) for w in window)
                    candidate = datetime.combine(current_day, t_from)
                    latest_end = datetime.combine(current_day, t_to)
                else:
                    candidate = datetime.combine(current_day, time(0, 0))
                    latest_end = candidate + timedelta(days=1)
                while candidate + length <= latest_end and len(found) < limit:
                    end = candidate + length
                    if self._slot_is_free(conn, outlet_id, candidate, end, plot_id):
                        found.append(Slot(outlet_id, candidate, end))
                        candidate = end          # next suggestion starts after this one
                    else:
                        candidate += SLOT
                if len(found) >= limit:
                    break
        return found

    def _slot_is_free(self, conn: sqlite3.Connection, outlet_id: str, start: datetime,
                      end: datetime, plot_id: str | None) -> bool:
        if plot_id is not None:
            return not self._validate(conn, plot_id, start, end)
        if self._check_timing(conn, start, end) or self._check_capacity(conn, outlet_id, start, end):
            return False
        return not repository.list_active_bookings_for_outlet(outlet_id, start, end, conn=conn)

    # ------------------------------------------------------------------
    # Writes (each in one transaction: check the rules, then save)
    # ------------------------------------------------------------------

    def create_booking(self, plot_id: str, start: datetime, end: datetime) -> Booking:
        """Book a slot for the plot. Raises BookingRejected or NotFound."""
        with transaction() as conn:
            plot = self._get_plot(conn, plot_id)
            violations = self._validate(conn, plot_id, start, end)
            if violations:
                raise BookingRejected(violations)
            return repository.insert_booking(plot_id, plot["outlet_id"], start, end, conn=conn)

    def reschedule(self, booking_id: str, start: datetime, end: datetime) -> Booking:
        """Move the booking to the new time, keeping its ID; or change nothing."""
        with transaction() as conn:
            booking = self._get_active_booking(conn, booking_id)
            violations = [v for v in [self._check_change_window(conn, booking_id)] if v]
            violations += self._validate(conn, booking.plot_id, start, end, exclude_id=booking_id)
            if violations:
                raise BookingRejected(violations)
            repository.update_booking_times(booking_id, start, end, conn=conn)
            return Booking(booking_id, booking.plot_id, booking.outlet_id, start, end, "active")

    def cancel(self, booking_id: str) -> Booking:
        """Cancel the booking (it is kept, with status 'cancelled'). Raises BookingRejected (R5)."""
        with transaction() as conn:
            booking = self._get_active_booking(conn, booking_id)
            violation = self._check_change_window(conn, booking_id)
            if violation:
                raise BookingRejected([violation])
            repository.set_booking_status(booking_id, "cancelled", conn=conn)
            booking.status = "cancelled"
            return booking

    def create_approval_request(self, plot_id: str, start: datetime, end: datetime,
                                reason: str) -> ApprovalRequest:
        """Record a request that goes over the quota (R3). Every other rule must pass.
        Phase I only records it; the operator's decision is added in Phase II."""
        with transaction() as conn:
            violations = [v for v in self._validate(conn, plot_id, start, end) if v.rule != "R3"]
            if violations:
                raise BookingRejected(violations)
            return repository.insert_approval_request(plot_id, start, end, reason, conn=conn)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _current_rotation(self, conn: sqlite3.Connection) -> tuple[datetime, datetime]:
        rules = Rules.load(conn)
        now = self.now()
        start = datetime.combine(now.date(), ROTATION_START_TIME)
        start -= timedelta(days=(start.weekday() - ROTATION_START_WEEKDAY) % 7)
        if start > now:                      # e.g. Monday 05:00 still belongs to last week
            start -= timedelta(days=7)
        return start, start + timedelta(days=rules.rotation_days)

    def _quota_limit(self, conn: sqlite3.Connection, plot_id: str) -> float:
        plot = self._get_plot(conn, plot_id)
        return round(plot["area_ha"] * Rules.load(conn).quota_rate, 2)

    def _quota_used(self, conn: sqlite3.Connection, plot_id: str, exclude_id: str | None = None) -> float:
        start, end = self._current_rotation(conn)
        return repository.hours_booked(plot_id, start, end, exclude_id, conn=conn)

    @staticmethod
    def _get_plot(conn: sqlite3.Connection, plot_id: str) -> dict:
        plot = repository.get_plot(plot_id, conn=conn)
        if plot is None:
            raise NotFound(f"Unknown plot {plot_id}")
        return plot

    @staticmethod
    def _get_active_booking(conn: sqlite3.Connection, booking_id: str) -> Booking:
        booking = repository.get_booking(booking_id, conn=conn)
        if booking is None or booking.status != "active":
            raise NotFound(f"No active booking {booking_id}")
        return booking

