"""Groq client. The only module that calls the LLM.

    - main model from settings.main_model (openai/gpt-oss-120b)
    - on a rate-limit error, switch to settings.fallback_model (gpt-oss-20b)
    - one retry at most, with a time-out
    - record token usage for the audit log
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from shared.config import Settings


@dataclass
class LLMResponse:
    content: str | None
    tool_calls: list[dict[str, Any]] = field(default_factory=list)  # name, arguments, id
    usage: dict[str, int] = field(default_factory=dict)
    model: str = ""


class LLMClient:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def chat(self, messages: list[dict[str, Any]],
             tools: list[dict[str, Any]] | None = None) -> LLMResponse:
        """Send messages (and tool definitions) to Groq and return the reply or tool call."""
        raise NotImplementedError

    def _call_model(self, model: str, messages: list[dict[str, Any]],
                    tools: list[dict[str, Any]] | None) -> LLMResponse:
        raise NotImplementedError
