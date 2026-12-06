"""Audit logging. One row per turn in the audit_log table, personal details masked.

No SQL here: rows are written with data.repository.insert_audit_row.
"""
from __future__ import annotations

import json
import re
from typing import Any

from data import repository

EMAIL_PATTERN = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
AADHAAR_PATTERN = re.compile(r"\b\d{4}[ -]?\d{4}[ -]?\d{4}\b")      # 12-digit ID numbers
PHONE_CANDIDATE = re.compile(r"\+?\d[\d -]{8,}\d")                  # digits with spaces or dashes

def mask(text: str) -> str:
    """Remove personal details (email addresses, phone and ID numbers) before logging.
    Farmer, plot and booking IDs and dates are kept."""
    text = EMAIL_PATTERN.sub("[email]", text)
    text = AADHAAR_PATTERN.sub("[id-number]", text)

    def phone(match: re.Match) -> str:
        digits = sum(ch.isdigit() for ch in match.group())
        return "[phone]" if digits >= 10 else match.group()      # dates have only 8 digits

    return PHONE_CANDIDATE.sub(phone, text)

def log_turn(session_id: str, tools: list[dict[str, Any]], status: str | None, tokens: int) -> None:
    """Write one audit row: the tools called with their results, the turn's status and tokens used."""
    tools_json = mask(json.dumps(tools, default=str, ensure_ascii=False))
    repository.insert_audit_row(session_id, tools_json, status, tokens)
