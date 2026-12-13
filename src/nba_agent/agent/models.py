"""Data shapes the agent passes around.

- ``Plan`` is what the router decides. Claude returns it as structured output,
  so it's validated by Pydantic before any SQL runs. Every field is required
  (no defaults), so the JSON schema sent to the API makes the model fill them all.
- ``Draft`` is what the synthesis step returns: answer text plus the source ids it used.
- ``Citation`` and ``AgentResponse`` are the agent's public output. FastAPI (step 5)
  will return ``AgentResponse`` as its JSON body.
- ``AgentState`` is LangGraph's shared state: every node reads it and returns a
  partial update.
"""
from __future__ import annotations

import operator
from typing import Annotated, Literal, Optional, TypedDict

from pydantic import BaseModel, Field

Route = Literal["sql", "rag", "both"]


class Plan(BaseModel):
    route: Route = Field(description="sql = numbers from game logs; rag = scouting report prose; both = needs both")
    players: list[str] = Field(description="Player slugs the question is about, e.g. nikola-jokic")
    sql: Optional[str] = Field(description="One SQLite SELECT query when route is sql or both, else null")
    search_query: Optional[str] = Field(
        description="Query for the scouting-report search when route is rag or both, else null")
    reasoning: str = Field(description="One sentence on why this route")


class Draft(BaseModel):
    answer: str = Field(description="The answer, with [S1]/[R1]-style markers after each claim")
    used_sources: list[str] = Field(description="Ids of the sources the answer relies on")


class Citation(BaseModel):
    id: str                                  # "S1" for SQL results, "R1".."Rn" for report chunks
    kind: Literal["sql", "report"]
    label: str                               # human-readable, e.g. "Nikola Jokic - Defensive Report - Defensive Role"
    source: str                              # file path of the report, or the database file
    chunk_id: Optional[str] = None           # report chunks only
    sql: Optional[str] = None                # SQL results only


class AgentResponse(BaseModel):
    question: str
    answer: str
    route: Route
    players: list[str]
    citations: list[Citation]
    sql: list[str] = Field(default_factory=list, description="Queries that ran, in order (includes repaired ones)")
    mode: str                                # "claude" or "offline": which brain answered
    latency_ms: float
    timings_ms: dict[str, float] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


def _merge(a: dict, b: dict) -> dict:
    return {**a, **b}


class AgentState(TypedDict, total=False):
    """LangGraph merges each node's returned dict into this.

    Most keys are overwritten by the latest write. ``Annotated[..., reducer]`` keys
    are combined instead, so every node can add its own timing or warning
    without clobbering the others.
    """
    question: str
    plan: Plan
    sql_result: object             # sql_tool.SQLResult
    sql_attempts: int
    sql_history: Annotated[list[str], operator.add]
    hits: list                     # list[rag.store.Hit]
    draft: Draft
    mode: str
    timings_ms: Annotated[dict[str, float], _merge]
    warnings: Annotated[list[str], operator.add]
