"""Groq client. The only module that calls the LLM.
    - main model from settings.main_model (openai/gpt-oss-120b)
    - on a rate-limit error, or if the model is not available, switch to
      settings.fallback_model (openai/gpt-oss-20b), which has its own limits
    - one retry at most for temporary problems (time-out, connection, server
      error, or a badly formed tool call from the model)
    - token usage is returned with every response, for the audit log

Any problem that cannot be solved this way raises LLMError, so the agent
can reply with FAILED instead of crashing.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

import groq

from shared.config import Settings, load_settings

log = logging.getLogger(__name__)

TIMEOUT_SECONDS = 30
MAX_COMPLETION_TOKENS = 1024     # includes the model's hidden reasoning tokens
REASONING_EFFORT = "low"         # gpt-oss models: less hidden reasoning, fewer tokens

class LLMError(Exception):
    """Groq could not give an answer: limits reached, unreachable, or the request was rejected."""

@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]          # parsed JSON; {} if the model sent invalid JSON
    raw_arguments: str = ""            # exactly what the model sent

@dataclass
class LLMResponse:
    content: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)   # prompt, completion, total, cached tokens
    model: str = ""

    def assistant_message(self) -> dict[str, Any]:
        """This response as a message for the conversation history sent back to the LLM."""
        message: dict[str, Any] = {"role": "assistant", "content": self.content or ""}
        if self.tool_calls:
            message["tool_calls"] = [
                {"id": call.id, "type": "function",
                 "function": {"name": call.name, "arguments": call.raw_arguments}}
                for call in self.tool_calls
            ]
        return message

class LLMClient:
    def __init__(self, settings: Settings | None = None, client: Any | None = None) -> None:
        """client: a Groq client"""
        self.settings = settings or load_settings()
        self._client = client or groq.Groq(
            api_key=self.settings.groq_api_key,
            timeout=TIMEOUT_SECONDS,
            max_retries=0, # retries handled in this class
        )

    def chat(self, messages: list[dict[str, Any]],
             tools: list[dict[str, Any]] | None = None) -> LLMResponse:
        """Send messages (and tool definitions) to Groq and return the reply or tool call."""
        models = [self.settings.main_model]
        if self.settings.fallback_model and self.settings.fallback_model != self.settings.main_model:
            models.append(self.settings.fallback_model)

        retry_available = True
        last_error: Exception | None = None
        index = 0
        while index < len(models):
            model = models[index]
            try:
                return self._call_model(model, messages, tools)
            except (groq.RateLimitError, groq.NotFoundError) as error:
                log.warning("%s unavailable (%s); trying the fallback model", model, error.status_code)
                last_error = error
                index += 1                                     # next model
            except groq.AuthenticationError as error:
                raise LLMError("The Groq API key was rejected. Check GROQ_API_KEY in .env.") from error
            except (groq.APITimeoutError, groq.APIConnectionError, groq.InternalServerError) as error:
                last_error = error
                if not retry_available:
                    break
                log.warning("Temporary problem with %s (%s); retrying once", model, type(error).__name__)
                retry_available = False                        # same model again
            except groq.BadRequestError as error:
                last_error = error
                if "tool_use_failed" in str(error) and retry_available:
                    log.warning("%s produced a badly formed tool call; retrying once", model)
                    retry_available = False
                    continue
                raise LLMError(f"Groq rejected the request: {error}") from error
            except groq.APIStatusError as error:
                raise LLMError(f"Groq returned HTTP {error.status_code}") from error
        raise LLMError("The language model is not available right now.") from last_error

    def _call_model(self, model: str, messages: list[dict[str, Any]],
                    tools: list[dict[str, Any]] | None) -> LLMResponse:
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": 0,
            "max_completion_tokens": MAX_COMPLETION_TOKENS,
            "extra_body": {"reasoning_effort": REASONING_EFFORT},
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        response = self._client.chat.completions.create(**kwargs)
        return self._parse(response, model)

    @staticmethod
    def _parse(response: Any, model: str) -> LLMResponse:
        message = response.choices[0].message
        tool_calls = []
        for call in getattr(message, "tool_calls", None) or []:
            raw = call.function.arguments or ""
            try:
                arguments = json.loads(raw) if raw else {}
                if not isinstance(arguments, dict):
                    arguments = {}
            except ValueError:
                arguments = {}                  # the tool will report the missing arguments
            tool_calls.append(ToolCall(call.id, call.function.name, arguments, raw))

        usage = getattr(response, "usage", None)
        details = getattr(usage, "prompt_tokens_details", None)
        usage_dict = {
            "prompt_tokens": getattr(usage, "prompt_tokens", 0) or 0,
            "completion_tokens": getattr(usage, "completion_tokens", 0) or 0,
            "total_tokens": getattr(usage, "total_tokens", 0) or 0,
            "cached_tokens": getattr(details, "cached_tokens", 0) or 0,
        }
        return LLMResponse(message.content, tool_calls, usage_dict, getattr(response, "model", model) or model)
