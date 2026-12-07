"""Tests for api/audit.py."""
from api.audit import log_turn, mask
from data import db


def test_mask_removes_personal_details():
    text = "Call me on +91 98765 43210 or 9876543210, mail ram@example.com, Aadhaar 1234 5678 9012"
    masked = mask(text)
    assert "98765" not in masked and "9876543210" not in masked
    assert "ram@example.com" not in masked
    assert "1234 5678 9012" not in masked
    assert masked.count("[phone]") == 2
    assert "[email]" in masked and "[id-number]" in masked


def test_mask_keeps_ids_dates_and_times():
    text = '{"plot_id": "P-17", "booking_id": "B-0001", "date": "2026-12-08", "start": "2026-12-08T06:00", "hours": 4}'
    assert mask(text) == text


def test_log_turn_writes_a_masked_row(seeded_db):
    tools = [{"name": "book_slot", "arguments": {"plot_id": "P-17", "note": "call 9876543210"},
              "status": "AWAITING_CONFIRMATION"}]
    log_turn("s1", tools, None, 250)
    with db.connection() as conn:
        row = conn.execute("SELECT * FROM audit_log").fetchone()
    assert (row["session_id"], row["status"], row["tokens_used"]) == ("s1", None, 250)
    assert "book_slot" in row["tools_json"]
    assert "9876543210" not in row["tools_json"]
