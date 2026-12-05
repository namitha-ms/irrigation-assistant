"""Allocation engine: rules R1-R6 and booking operations.

Rules (see D1, section 5):
    R1 capacity      every 30-minute slot stays within the distributary capacity
    R2 timing        1-6 hours, starts on the hour or half hour, inside the
                     current 7-day rotation, not in the past
    R3 quota         hours per rotation <= area_ha * quota_rate
    R4 overlap       no overlap on the same outlet or for the same plot
    R5 change window reschedule/cancel only up to 2 hours before the start
All writes run inside data.db.transaction() and re-check the rules.
"""
from __future__ import annotations

from datetime import date, datetime

from shared.models import ApprovalRequest, Booking, RuleViolation, Slot


class AllocationEngine:
    def validate_booking(self, plot_id: str, start: datetime, end: datetime,
                         exclude_id: str | None = None) -> list[RuleViolation]:
        """Check R1-R4 (and R5 when exclude_id is a booking being moved).

        Returns an empty list when the booking is allowed.
        exclude_id: booking to ignore in the checks (used when rescheduling).
        """
        raise NotImplementedError

    # ----- individual rules -----
    def check_capacity(self, outlet_id: str, start: datetime, end: datetime,
                       exclude_id: str | None = None) -> RuleViolation | None:
        """R1: check every 30-minute slot of the booking."""
        raise NotImplementedError

    def check_timing(self, start: datetime, end: datetime) -> RuleViolation | None:
        """R2: length, start boundary, rotation window, not in the past."""
        raise NotImplementedError

    def check_quota(self, plot_id: str, hours: float,
                    exclude_id: str | None = None) -> RuleViolation | None:
        """R3: fairness quota for the current rotation."""
        raise NotImplementedError

    def check_overlap(self, plot_id: str, outlet_id: str, start: datetime, end: datetime,
                      exclude_id: str | None = None) -> RuleViolation | None:
        """R4: no double booking on the outlet or for the plot."""
        raise NotImplementedError

    def check_change_window(self, booking_id: str) -> RuleViolation | None:
        """R5: changes allowed only up to 2 hours before the start."""
        raise NotImplementedError

    # ----- queries -----
    def find_free_slots(self, outlet_id: str, day: date, hours: float,
                        window: tuple[str, str] | None = None, limit: int = 3) -> list[Slot]:
        """Return up to `limit` slots of the given length that pass R1-R4."""
        raise NotImplementedError

    def quota_used(self, plot_id: str) -> float:
        """Hours booked by the plot in the current rotation."""
        raise NotImplementedError

    # ----- writes (each inside one transaction) -----
    def create_booking(self, plot_id: str, start: datetime, end: datetime) -> Booking:
        raise NotImplementedError

    def reschedule(self, booking_id: str, start: datetime, end: datetime) -> Booking:
        """Release the old slot and book the new one, or change nothing."""
        raise NotImplementedError

    def cancel(self, booking_id: str) -> None:
        raise NotImplementedError

    def create_approval_request(self, plot_id: str, start: datetime, end: datetime,
                                reason: str) -> ApprovalRequest:
        """Phase I: only records the request with status 'pending'."""
        raise NotImplementedError
