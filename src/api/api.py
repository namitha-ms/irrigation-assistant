"""FastAPI backend.

Run from the src/ folder:
    uvicorn api.api:app --port 8000

Endpoints:
    POST /chat        ChatRequest -> ChatResponse
    GET  /approvals   pending approval requests (read-only, for the operator)
    GET  /health      simple health check

Interactive API docs: http://localhost:8000/docs
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from functools import lru_cache
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from agent.agent import Agent
from agent.llm import LLMClient
from allocation.allocation import AllocationEngine
from api import audit
from data import repository
from data.db import init_db
from memory.memory import MemoryManager
from shared.config import load_settings
from shared.models import ChatRequest, ChatResponse, Status
from tools.tools import ToolExecutor

log = logging.getLogger(__name__)

FAILED_REPLY = "Sorry, something went wrong on our side. Nothing was booked. Please try again shortly."
INVALID_REPLY = "Sorry, I could not read that message. Please send a message of 1 to 1000 characters."

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()                          # make sure the tables exist (safe to run every start)
    yield

app = FastAPI(title="Irrigation Assistant API", lifespan=lifespan)

@lru_cache(maxsize=1)
def get_agent() -> Agent:
    """The one Agent shared by all requests, created on first use.
    Tests replace it through app.dependency_overrides."""
    settings = load_settings()
    engine = AllocationEngine()
    return Agent(LLMClient(settings), MemoryManager(engine=engine), ToolExecutor(engine),
                 max_tool_calls=settings.max_tool_calls)

# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@app.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest, agent: Agent = Depends(get_agent)) -> ChatResponse:
    """Pass the message to the agent, log the turn, and return the reply with its result label."""
    turn = agent.handle_message(req.session_id, req.message)
    try:
        status = turn.response.status.value if turn.response.status else None
        audit.log_turn(req.session_id, turn.tools_called, status, turn.tokens_used)
    except Exception:
        log.exception("Could not write the audit row for session %s", req.session_id)   # reply anyway
    return turn.response

@app.get("/approvals")
def approvals() -> list[dict[str, Any]]:
    """Pending approval requests, for the operator's read-only list."""
    return [
        {"request_id": r.request_id, "plot_id": r.plot_id,
         "start": repository.to_db_time(r.start), "end": repository.to_db_time(r.end),
         "reason": r.reason, "status": r.status}
        for r in repository.list_pending_approvals()
    ]

@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}

# ---------------------------------------------------------------------------
# Errors: always answer in the same shape as a chat reply, never crash
# ---------------------------------------------------------------------------
@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(status_code=422, content={
        "session_id": "", "reply": INVALID_REPLY, "status": Status.FAILED.value,
        "errors": [error.get("msg", "") for error in exc.errors()],
    })

@app.exception_handler(Exception)
async def unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    log.exception("Unexpected error on %s", request.url.path)
    return JSONResponse(status_code=500, content={
        "session_id": "", "reply": FAILED_REPLY, "status": Status.FAILED.value,
    })
