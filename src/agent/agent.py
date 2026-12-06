"""Agent loop: coordinates memory, the LLM and the tools for each turn.

Steps (see the design document, section 3 and the sequence diagrams):
    1. check input, and identify the farmer from an ID such as "F-07"
    2. a plain "yes" or "no" to an action waiting for confirmation is handled
       here, without the LLM
    3. build context (fixed prompt + profile + dialogue state + recent messages)
    4. call the LLM with the tool definitions; run any tool call through
       ToolExecutor and send the result back (at most 3 tool calls per turn)
    5. verify the reply against the tool results; use a template if it does not match
    6. save memory
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any

from agent.llm import LLMClient, LLMError
from agent.prompts import (LLM_UNAVAILABLE_REPLY, NOT_CONFIRMED_REPLY, REPLY_TEMPLATES,
                           SYSTEM_PROMPT, build_context)
from memory.memory import MemoryManager
from shared.models import ActionResult, ChatResponse, DialogueState, SessionMemory, Status
from tools.tools import ToolExecutor

log = logging.getLogger(__name__)

FARMER_ID_PATTERN = re.compile(r"\bF\s*-?\s*(\d{1,3})\b", re.IGNORECASE)
YES_WORDS = {"yes", "y", "yeah", "yep", "ok", "okay", "sure", "confirm", "confirmed",
             "go ahead", "please do", "do it", "book it", "haan", "han", "ha"}
NO_WORDS = {"no", "n", "nope", "cancel", "dont", "don't", "do not", "stop", "nahi", "na"}
FILLER_WORDS = {"please", "thanks", "thank", "you", "sir", "ji", "it"}
# Words that turn a yes/no into a new request, e.g. "ok but at 7 instead".
CHANGE_WORDS = {"but", "instead", "change", "make", "different", "another", "other", "only"}
# Words that claim an action happened. Only allowed when a tool returned SUCCESS.
CLAIM_PATTERN = re.compile(r"\b(booked|reserved|rescheduled|cancelled|canceled|has been confirmed)\b", re.IGNORECASE)
NEGATED_CLAIM = re.compile(r"\b(not|n't|never)\s+(been\s+)?(booked|reserved|rescheduled|cancelled|canceled)\b", re.IGNORECASE)
# Characters the LLM sometimes uses that look odd in a chat window.
ODD_CHARACTERS = str.maketrans({" ": " ", " ": " ", " ": " ",
                                "‑": "-", "‐": "-", "‒": "-"})
SHOWN_STATUSES = {Status.SUCCESS, Status.SIMULATED, Status.FAILED, Status.PENDING_APPROVAL}

@dataclass
class AgentTurn:
    """Everything about one turn: the reply for the farmer, plus details for the audit log."""
    response: ChatResponse
    tools_called: list[dict[str, Any]] = field(default_factory=list)   # name, arguments, status
    tokens_used: int = 0

class Agent:
    def __init__(self, llm: LLMClient, memory: MemoryManager, tools: ToolExecutor,
                 max_tool_calls: int = 3) -> None:
        self.llm = llm
        self.memory = memory
        self.tools = tools
        self.max_tool_calls = max_tool_calls

    # ------------------------------------------------------------------
    # One turn
    # ------------------------------------------------------------------
    def handle_message(self, session_id: str, text: str) -> AgentTurn:
        """Handle one farmer message and return the reply with its result label.
        Never raises: any unexpected problem becomes a FAILED reply."""
        try:
            memory = self.memory.load(session_id)
            turn = self._handle(memory, text.strip())
            self.memory.add_message(memory, "user", text.strip())
            self.memory.add_message(memory, "assistant", turn.response.reply)
            self.memory.save(session_id, memory)
            return turn
        except Exception:
            log.exception("Turn failed for session %s", session_id)
            return AgentTurn(ChatResponse(session_id=session_id, reply=LLM_UNAVAILABLE_REPLY,
                                          status=Status.FAILED))

    def _handle(self, memory: SessionMemory, text: str) -> AgentTurn:
        state = memory.state
        problem = self._check_input(text, state)
        if problem:
            return self._turn(memory, problem, None)

        confirmation = self._handle_confirmation(text, memory)
        if confirmation:
            return confirmation

        messages = self._build_messages(memory, text)
        try:
            reply, results, tools_called, tokens = self._run_loop(messages, state)
        except LLMError as error:
            log.warning("LLM unavailable: %s", error)
            return self._turn(memory, LLM_UNAVAILABLE_REPLY, Status.FAILED)

        reply = self._verify_reply(reply, results, state)
        status = self._shown_status(results)
        return self._turn(memory, reply, status, tools_called, tokens)

    # ------------------------------------------------------------------
    # Step 1: input and farmer identification
    # ------------------------------------------------------------------
    def _check_input(self, text: str, state: DialogueState) -> str | None:
        """Return a reply for invalid input or an unknown farmer ID, or None if all is fine.
        A valid farmer ID in the message is saved in the dialogue state."""
        if not text:
            return "Please type a message."
        match = FARMER_ID_PATTERN.search(text)
        if match:
            farmer_id = f"F-{int(match.group(1)):02d}"
            if self.memory.get_farmer_profile(farmer_id) is None:
                return f"I could not find farmer ID {farmer_id}. Please check it and try again."
            if farmer_id != state.farmer_id:          # a different farmer: start their state afresh
                state.farmer_id = farmer_id
                state.known_details, state.booking_in_focus, state.pending = {}, None, None
        return None

    # ------------------------------------------------------------------
    # Step 2: yes / no to an action waiting for confirmation
    # ------------------------------------------------------------------
    def _handle_confirmation(self, text: str, memory: SessionMemory) -> AgentTurn | None:
        """If an action is pending and the text is a plain yes/no, handle it here.
        Anything else returns None and goes to the LLM, which sees the pending action."""
        state = memory.state
        if state.pending is None:
            return None
        answer = self._yes_or_no(text)
        if answer is None:
            return None
        if answer == "no":
            state.pending = None
            return self._turn(memory, NOT_CONFIRMED_REPLY, None)

        result = self.tools.confirm_pending(state)
        tools_called = [{"name": f"confirm:{state.pending.tool_name}", "arguments": state.pending.args,
                         "status": result.status.value}]
        state.pending = None
        state.last_result = result.to_dict()
        if result.status == Status.SUCCESS and result.data.get("booking_id"):
            state.booking_in_focus = result.data["booking_id"]
        reply = REPLY_TEMPLATES[result.status].format(message=result.message)
        if result.simulated:
            reply += " " + ", ".join(result.simulated) + ": SIMULATED, not sent."
        return self._turn(memory, reply, result.status, tools_called)

    @staticmethod
    def _yes_or_no(text: str) -> str | None:
        """'yes', 'no', or None if the message is anything more than a short yes or no."""
        if any(ch.isdigit() for ch in text):          # times or IDs: a new request, not a yes/no
            return None
        cleaned = re.sub(r"[^\w\s']", " ", text.lower()).split()
        if not cleaned or len(cleaned) > 4 or set(cleaned) & CHANGE_WORDS:
            return None
        phrase = " ".join(word for word in cleaned if word not in FILLER_WORDS)
        words = set(phrase.split())
        is_yes = phrase in YES_WORDS or bool(words & YES_WORDS)
        is_no = phrase in NO_WORDS or bool(words & NO_WORDS)
        if is_yes and not is_no:
            return "yes"
        if is_no and not is_yes:
            return "no"
        return None

    # ------------------------------------------------------------------
    # Steps 3 and 4: context, LLM and tools
    # ------------------------------------------------------------------
    def _build_messages(self, memory: SessionMemory, text: str) -> list[dict[str, Any]]:
        state = memory.state
        profile = self.memory.get_farmer_profile(state.farmer_id) if state.farmer_id else None
        engine = self.tools.engine
        context = build_context(profile, state, engine.now(), engine.current_rotation())
        return ([{"role": "system", "content": SYSTEM_PROMPT},       # identical every call: cached
                 {"role": "system", "content": context}]
                + [{"role": m["role"], "content": m["content"]} for m in memory.recent_messages]
                + [{"role": "user", "content": text}])

    def _run_loop(self, messages: list[dict[str, Any]], state: DialogueState
                  ) -> tuple[str, list[ActionResult], list[dict[str, Any]], int]:
        """Call the LLM, run tool calls, repeat. Returns the reply, the tool results,
        a log of the tools called and the tokens used. Raises LLMError."""
        results: list[ActionResult] = []
        tools_called: list[dict[str, Any]] = []
        tokens = 0
        while True:
            # Once the tool-call limit is reached, ask for a final answer without tools.
            tools = self.tools.schemas() if len(tools_called) < self.max_tool_calls else None
            response = self.llm.chat(messages, tools=tools)
            tokens += response.usage.get("total_tokens", 0)
            if not response.tool_calls or tools is None:
                return response.content or "", results, tools_called, tokens

            messages.append(response.assistant_message())
            for call in response.tool_calls:
                result = self.tools.execute(call.name, call.arguments, state)
                results.append(result)
                tools_called.append({"name": call.name, "arguments": call.arguments,
                                     "status": result.status.value})
                self._remember_result(state, call.name, call.arguments, result)
                messages.append({"role": "tool", "tool_call_id": call.id,
                                 "content": json.dumps(result.to_dict(), default=str, ensure_ascii=False)})

    @staticmethod
    def _remember_result(state: DialogueState, name: str, arguments: dict[str, Any],
                         result: ActionResult) -> None:
        """Update the dialogue state after a tool call."""
        state.last_result = result.to_dict()
        if result.pending:
            state.pending = result.pending                 # replaces any older pending action
        if name == "book_slot":
            state.known_details.update({key: arguments[key] for key in ("plot_id", "date", "start_time", "hours")
                                        if key in arguments})

    # ------------------------------------------------------------------
    # Step 5: reply check
    # ------------------------------------------------------------------
    def _verify_reply(self, reply: str, results: list[ActionResult], state: DialogueState) -> str:
        """Make sure the reply does not claim something the results do not support."""
        reply = reply.translate(ODD_CHARACTERS).strip()
        last = results[-1] if results else None
        succeeded = any(r.status == Status.SUCCESS for r in results)

        claims_action = bool(CLAIM_PATTERN.search(reply)) and not NEGATED_CLAIM.search(reply)
        if claims_action and not succeeded:
            log.warning("Reply claimed an action without SUCCESS; using a template: %r", reply)
            reply = ""

        if last is not None and last.status == Status.AWAITING_CONFIRMATION and "?" not in reply:
            return f"Shall I {last.pending.summary}?"
        if not reply:
            if last is not None and last.status in REPLY_TEMPLATES:
                return REPLY_TEMPLATES[last.status].format(message=last.message)
            if state.pending is not None:
                return f"Shall I {state.pending.summary}?"
            return "Sorry, I did not understand that. Could you say it another way?"
        return reply

    @staticmethod
    def _shown_status(results: list[ActionResult]) -> Status | None:
        """The result label for this turn: the last result the farmer should see.
        AWAITING_CONFIRMATION is internal, so a confirmation question has no label."""
        for result in reversed(results):
            if result.status in SHOWN_STATUSES:
                return result.status
            if result.status == Status.AWAITING_CONFIRMATION:
                return None
        return None

    @staticmethod
    def _turn(memory: SessionMemory, reply: str, status: Status | None,
              tools_called: list[dict[str, Any]] | None = None, tokens: int = 0) -> AgentTurn:
        return AgentTurn(ChatResponse(session_id=memory.session_id, reply=reply, status=status),
                         tools_called or [], tokens)
