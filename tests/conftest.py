"""Shared test fixtures.

Every test that uses these gets its own temporary database file, so tests
never touch the real database and never affect each other.

TODO: add a fake LLM client that returns recorded responses, so normal
tests never call Groq.
"""
import pytest

from data import db
from data.seed import seed


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    """An empty database with all tables created."""
    path = tmp_path / "test.db"
    monkeypatch.setenv("DB_PATH", str(path))
    db.init_db()
    return path


@pytest.fixture
def seeded_db(temp_db):
    """A database with the seed data (F-07 / P-17 on D2-O3, F-12 / P-30 on D2-O1)."""
    with db.transaction() as conn:
        seed(conn)
    return temp_db
