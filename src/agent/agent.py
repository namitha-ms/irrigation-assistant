"""Agent loop: coordinates memory, the LLM and the tools for each turn.

Steps (see the design document, section 3 and the sequence diagrams):
    1. check input; a plain "yes"/"no" to a pending action is handled without the LLM
    2. build context (fixed prompt + profile + dialogue state + recent messages)
    3. call the LLM with the tool definitions
    4. run any tool call through ToolExecutor (at most 3 per turn)
    5. let the LLM write the reply from the tool results
    6. verify the reply against the ActionResult; use a template if it does not match
    7. save memory
"""
from __future__ import annotations

from typing import Any

from agent.llm import LLMClient
from memory.memory import MemoryManager
from shared.models import ActionResult, ChatResponse, DialogueState, SessionMemory
from tools.tools import ToolExecutor


class Agent:
    def __init__(self, llm: LLMClient, memory: MemoryManager, tools: ToolExecutor,
                 max_tool_calls: int = 3) -> None:
        self.llm = llm
        self.memory = memory
        self.tools = tools
        self.max_tool_calls = max_tool_calls

    def handle_message(self, session_id: str, text: str) -> ChatResponse:
        """Handle one farmer message and return the reply with its result label."""
        raise NotImplementedError

    def _check_input(self, text: str, state: DialogueState) -> str | None:
        """Return an error message for invalid input, or None if the input is fine."""
        raise NotImplementedError

    def _handle_confirmation(self, text: str, memory: SessionMemory) -> ChatResponse | None:
        """If an action is pending and the text is a plain yes/no, handle it here."""
        raise NotImplementedError

    def _build_messages(self, memory: SessionMemory, text: str) -> list[dict[str, Any]]:
        raise NotImplementedError

    def _run_loop(self, messages: list[dict[str, Any]],
                  state: DialogueState) -> tuple[str, list[ActionResult]]:
        """Call the LLM, run tool calls, repeat; return the reply and the tool results."""
        raise NotImplementedError

    def _verify_reply(self, reply: str, results: list[ActionResult]) -> str:
        """Make sure the reply does not claim something the results do not support."""
        raise NotImplementedError
