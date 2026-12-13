"""Request and response bodies for the HTTP API.

The query response is the agent's own ``AgentResponse`` (``agent/models.py``):
FastAPI validates it against that model and publishes its JSON schema at /docs,
so the API contract and the agent's output can't drift apart.
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class QueryRequest(BaseModel):
    question: str = Field(min_length=3, max_length=500, examples=["How does SGA generate steals?"])


class HealthResponse(BaseModel):
    status: str                      # "ok" once the agent is loaded
    mode: str                        # "claude" or "offline": which brain answers
    model: str | None = None         # Claude model id when mode is "claude"
    players: int
    games: int                       # rows in the player_game_logs table
    chunks: int                      # report chunks in the Chroma collection
    startup_ms: float                # how long loading the agent took
    uptime_s: float


class ErrorResponse(BaseModel):
    detail: str
    request_id: str | None = None
