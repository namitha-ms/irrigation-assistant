"""Offline tests for agent/llm.py. A fake Groq client is used: no network, no tokens."""
import json
from types import SimpleNamespace

import groq
import httpx
import pytest

from agent.llm import LLMClient, LLMError
from shared.config import Settings

REQUEST = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
SETTINGS = Settings(groq_api_key="test-key", main_model="main-model", fallback_model="fallback-model",
                    db_path=None, api_url="")
MESSAGES = [{"role": "user", "content": "hello"}]


def status_error(cls, code, message="error"):
    """Build a Groq HTTP error the same way the Groq library does."""
    return cls(message, response=httpx.Response(code, request=REQUEST), body=None)


def text_response(content, model="main-model"):
    message = SimpleNamespace(content=content, tool_calls=None)
    usage = SimpleNamespace(prompt_tokens=100, completion_tokens=20, total_tokens=120,
                            prompt_tokens_details=SimpleNamespace(cached_tokens=80))
    return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=usage, model=model)


def tool_response(name, arguments, call_id="call_1"):
    raw = arguments if isinstance(arguments, str) else json.dumps(arguments)
    call = SimpleNamespace(id=call_id, function=SimpleNamespace(name=name, arguments=raw))
    message = SimpleNamespace(content=None, tool_calls=[call])
    usage = SimpleNamespace(prompt_tokens=150, completion_tokens=30, total_tokens=180)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=usage, model="main-model")


class FakeGroq:
    """Stands in for groq.Groq. Each item in `outcomes` is returned, or raised if it is an exception."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def client_with(*outcomes):
    fake = FakeGroq(*outcomes)
    return LLMClient(SETTINGS, client=fake), fake


# ----- reading responses -----

def test_text_reply_and_usage():
    llm, _ = client_with(text_response("Hello farmer"))
    response = llm.chat(MESSAGES)
    assert response.content == "Hello farmer"
    assert response.tool_calls == []
    assert response.usage == {"prompt_tokens": 100, "completion_tokens": 20,
                              "total_tokens": 120, "cached_tokens": 80}


def test_tool_call_is_parsed():
    args = {"plot_id": "P-17", "date": "2026-12-08", "start_time": "06:00", "hours": 4}
    llm, _ = client_with(tool_response("book_slot", args))
    call = llm.chat(MESSAGES, tools=[{"type": "function"}]).tool_calls[0]
    assert (call.id, call.name, call.arguments) == ("call_1", "book_slot", args)


def test_invalid_tool_arguments_become_empty():
    llm, _ = client_with(tool_response("book_slot", "{not json"))
    call = llm.chat(MESSAGES).tool_calls[0]
    assert call.arguments == {}
    assert call.raw_arguments == "{not json"


def test_assistant_message_for_history():
    llm, _ = client_with(tool_response("book_slot", {"plot_id": "P-17"}))
    message = llm.chat(MESSAGES).assistant_message()
    assert message["role"] == "assistant"
    assert message["tool_calls"][0]["function"] == {"name": "book_slot", "arguments": '{"plot_id": "P-17"}'}


# ----- what is sent -----

def test_request_settings():
    llm, fake = client_with(text_response("ok"))
    tools = [{"type": "function", "function": {"name": "book_slot"}}]
    llm.chat(MESSAGES, tools=tools)
    sent = fake.calls[0]
    assert sent["model"] == "main-model"
    assert sent["tools"] == tools and sent["tool_choice"] == "auto"
    assert sent["temperature"] == 0
    assert sent["extra_body"] == {"reasoning_effort": "low"}


def test_no_tools_sent_when_none_given():
    llm, fake = client_with(text_response("ok"))
    llm.chat(MESSAGES)
    assert "tools" not in fake.calls[0]


# ----- fallback and retry -----

def test_rate_limit_switches_to_fallback_model():
    llm, fake = client_with(status_error(groq.RateLimitError, 429), text_response("ok", "fallback-model"))
    assert llm.chat(MESSAGES).model == "fallback-model"
    assert [c["model"] for c in fake.calls] == ["main-model", "fallback-model"]


def test_model_not_available_switches_to_fallback():
    llm, fake = client_with(status_error(groq.NotFoundError, 404), text_response("ok"))
    llm.chat(MESSAGES)
    assert fake.calls[1]["model"] == "fallback-model"


def test_both_models_rate_limited():
    llm, _ = client_with(status_error(groq.RateLimitError, 429), status_error(groq.RateLimitError, 429))
    with pytest.raises(LLMError):
        llm.chat(MESSAGES)


def test_timeout_is_retried_once_on_the_same_model():
    llm, fake = client_with(groq.APITimeoutError(request=REQUEST), text_response("ok"))
    assert llm.chat(MESSAGES).content == "ok"
    assert [c["model"] for c in fake.calls] == ["main-model", "main-model"]


def test_only_one_retry():
    llm, fake = client_with(groq.APIConnectionError(request=REQUEST), groq.APIConnectionError(request=REQUEST))
    with pytest.raises(LLMError):
        llm.chat(MESSAGES)
    assert len(fake.calls) == 2


def test_badly_formed_tool_call_is_retried_once():
    bad = status_error(groq.BadRequestError, 400, "tool_use_failed: could not parse tool call")
    llm, fake = client_with(bad, tool_response("book_slot", {"plot_id": "P-17"}))
    assert llm.chat(MESSAGES).tool_calls[0].name == "book_slot"
    assert len(fake.calls) == 2


def test_wrong_api_key_fails_at_once():
    llm, fake = client_with(status_error(groq.AuthenticationError, 401))
    with pytest.raises(LLMError, match="API key"):
        llm.chat(MESSAGES)
    assert len(fake.calls) == 1


def test_other_bad_request_is_not_retried():
    llm, fake = client_with(status_error(groq.BadRequestError, 400, "invalid message format"))
    with pytest.raises(LLMError):
        llm.chat(MESSAGES)
    assert len(fake.calls) == 1
