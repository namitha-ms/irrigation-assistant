"""Audit logging. One row per turn in the audit_log table, personal details masked."""
from __future__ import annotations

from typing import Any

from data import repository
from data.db import transaction


def log_turn(session_id: str, farmer_id: str | None, tools: list[dict[str, Any]],
             status: str | None, tokens: int) -> None:
    raise NotImplementedError


def mask(text: str) -> str:
    """Remove personal details (names, phone numbers) before logging."""
    raise NotImplementedError
