"""FastAPI backend.

Run from the src/ folder:
    uvicorn api.api:app --port 8000

Endpoints:
    POST /chat        ChatRequest -> ChatResponse
    GET  /approvals   pending approval requests (read-only, for the operator)
    GET  /health      simple health check
"""
from __future__ import annotations

from fastapi import FastAPI

from shared.models import ChatRequest, ChatResponse

app = FastAPI(title="Irrigation Assistant API")

# TODO: on startup, call init_db() and create the Agent
# (LLMClient, MemoryManager, ToolExecutor, AllocationEngine).
# TODO: add an error handler that returns a FAILED reply instead of crashing.


@app.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest) -> ChatResponse:
    """Pass the message to Agent.handle_message, then log the turn."""
    raise NotImplementedError


@app.get("/approvals")
def approvals() -> list[dict]:
    """Return pending approval requests for the operator's read-only list."""
    raise NotImplementedError


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
