"""Application settings, loaded from the .env file.

Shared by all modules. No secrets are stored in code: the Groq API key and
other settings come from the .env file (see .env.example).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

SRC_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = SRC_DIR.parent


@dataclass(frozen=True)
class Settings:
    groq_api_key: str
    main_model: str
    fallback_model: str
    db_path: Path
    api_url: str
    max_tool_calls: int = 3
    recent_messages: int = 6


def load_settings() -> Settings:
    """Read settings from the environment (and the .env file, if present)."""
    load_dotenv(ROOT_DIR / ".env")
    db_path = Path(os.getenv("DB_PATH", "src/data/irrigation-assistant.db"))
    if not db_path.is_absolute():
        db_path = ROOT_DIR / db_path  # relative paths are from the repository root
    return Settings(
        groq_api_key=os.getenv("GROQ_API_KEY", ""),
        main_model=os.getenv("MAIN_MODEL", "openai/gpt-oss-120b"),
        fallback_model=os.getenv("FALLBACK_MODEL", "openai/gpt-oss-20b"),
        db_path=db_path,
        api_url=os.getenv("API_URL", "http://localhost:8000"),
        max_tool_calls=int(os.getenv("MAX_TOOL_CALLS", "3")),
        recent_messages=int(os.getenv("RECENT_MESSAGES", "6")),
    )
