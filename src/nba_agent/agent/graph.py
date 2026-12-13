"""The LangGraph agent: route -> (sql -> [repair_sql -> sql]) -> (rag) -> synthesize.

                       ┌─────────── route = rag ──────────┐
                       │                                  ▼
    START ─► route ────┤                                 rag ─► synthesize ─► END
                       │                                  ▲          ▲
                       └─ route = sql/both ─► sql ─ both ─┘          │
                                              │ ▲  └──── sql only ───┘
                                     error,   ▼ │
                                   1st try   repair_sql

Each node is a plain function ``(state) -> partial update``. Routing decisions
live in small ``after_*`` functions passed to ``add_conditional_edges``, so the
whole control flow is visible in ``build_graph``.

Why SQL before RAG on "both"? A question like "Which rookie led the league in
blocks?" names no player. Retrieval without a player filter latched onto the
wrong report in the eval. Running SQL first finds the player (Wembanyama), and
the rag node then filters the search to his reports.
"""
from __future__ import annotations

import re
import time
from functools import lru_cache

from langgraph.graph import END, START, StateGraph

from nba_agent import config
from nba_agent.agent.entities import find_players
from nba_agent.agent.llm import Brain, OfflineBrain, default_brain
from nba_agent.agent.models import AgentResponse, AgentState, Citation, Plan
from nba_agent.agent.offline import rule_plan
from nba_agent.agent.retrieval_tool import search_reports
from nba_agent.agent.sql_tool import SQLResult, describe_schema, run_sql
from nba_agent.players import get_players

MAX_SQL_ATTEMPTS = 2  # first try + one repair


@lru_cache(maxsize=4)
def _schema(db_path: str) -> str:
    return describe_schema(db_path)


def _roster() -> str:
    return "\n".join(f"{p.slug}: {p.name} ({p.team}, {p.position}; aka {', '.join(p.aliases) or '-'})"
                     for p in get_players())


def _timed(name: str, start: float) -> dict:
    return {name: round((time.perf_counter() - start) * 1000, 1)}


def _players_in_rows(result: SQLResult | None) -> list[str]:
    """Roster players named in the first row of a SQL result.

    Only the first row: for "Which rookie led the league in blocks?" the query is
    ordered so row 1 is the answer, and rows 2-5 are runners-up whose reports
    would only dilute the search."""
    if not result or not result.ok or not result.rows:
        return []
    return find_players(" ".join(str(v) for v in result.rows[0]))


def build_graph(brain: Brain | None = None, db_path=config.DB_PATH, collection=None, k: int = config.TOP_K):
    """Compile the agent. ``brain`` and ``collection`` are injectable for tests."""
    brain = brain or default_brain()
    fallback = OfflineBrain()
    db_path = str(db_path)
    roster_slugs = {p.slug for p in get_players()}

    # ---- nodes ---------------------------------------------------------------
    def route(state: AgentState) -> dict:
        t, q, warnings = time.perf_counter(), state["question"], []
        hint = find_players(q)
        try:
            plan = brain.plan(q, _schema(db_path), _roster(), hint)
            mode = brain.name
        except Exception as e:  # network, auth, refusal: degrade instead of failing
            plan, mode = rule_plan(q), "offline"
            warnings.append(f"{brain.name} router failed ({type(e).__name__}: {e}); used keyword router")
        # Trust but verify: keep only real roster slugs, and add any the name matcher found.
        players = [s for s in plan.players if s in roster_slugs]
        players += [s for s in hint if s not in players]
        if plan.route in ("sql", "both") and not plan.sql:
            warnings.append("plan asked for SQL but wrote none; searching reports instead")
            plan = plan.model_copy(update={"route": "rag"})
        plan = plan.model_copy(update={"players": players, "search_query": plan.search_query or q})
        return {"plan": plan, "mode": mode, "sql_attempts": 0, "warnings": warnings,
                "timings_ms": _timed("route", t)}

    def sql(state: AgentState) -> dict:
        t = time.perf_counter()
        query = state["plan"].sql
        result = run_sql(query, db_path=db_path)
        return {"sql_result": result, "sql_attempts": state.get("sql_attempts", 0) + 1,
                "sql_history": [query], "timings_ms": _timed(f"sql_{state.get('sql_attempts', 0) + 1}", t)}

    def repair_sql(state: AgentState) -> dict:
        t, failed = time.perf_counter(), state["sql_result"]
        fixed = None
        try:
            fixed = brain.repair_sql(state["question"], _schema(db_path), failed.sql, failed.error)
        except Exception as e:
            return {"warnings": [f"SQL repair failed: {e}"], "sql_attempts": MAX_SQL_ATTEMPTS,
                    "timings_ms": _timed("repair_sql", t)}
        if not fixed:
            return {"sql_attempts": MAX_SQL_ATTEMPTS, "timings_ms": _timed("repair_sql", t)}
        return {"plan": state["plan"].model_copy(update={"sql": fixed}), "timings_ms": _timed("repair_sql", t)}

    def rag(state: AgentState) -> dict:
        t, plan = time.perf_counter(), state["plan"]
        players = plan.players or _players_in_rows(state.get("sql_result"))
        hits = search_reports(plan.search_query or state["question"], players, k=k, collection=collection)
        update = {"hits": hits, "timings_ms": _timed("rag", t)}
        if players != plan.players:
            update["plan"] = plan.model_copy(update={"players": players})
        return update

    def synthesize(state: AgentState) -> dict:
        t = time.perf_counter()
        result, hits = state.get("sql_result"), state.get("hits") or []
        sql_md = result.as_markdown() if result is not None else None
        sources = _format_sources(sql_md, result, hits)
        active = brain if state.get("mode") == brain.name else fallback
        warnings = []
        try:
            draft = active.synthesize(state["question"], sources, sql_md, hits)
        except Exception as e:
            draft = fallback.synthesize(state["question"], sources, sql_md, hits)
            warnings.append(f"{active.name} synthesis failed ({type(e).__name__}: {e}); used template answer")
        return {"draft": draft, "warnings": warnings, "timings_ms": _timed("synthesize", t)}

    # ---- edges ---------------------------------------------------------------
    def after_route(state: AgentState) -> str:
        return "rag" if state["plan"].route == "rag" else "sql"

    def after_sql(state: AgentState) -> str:
        res = state["sql_result"]
        if not res.ok and state["sql_attempts"] < MAX_SQL_ATTEMPTS:
            return "repair_sql"
        return "rag" if state["plan"].route == "both" else "synthesize"

    def after_repair(state: AgentState) -> str:
        if state["sql_attempts"] >= MAX_SQL_ATTEMPTS:  # repair gave up
            return "rag" if state["plan"].route == "both" else "synthesize"
        return "sql"

    g = StateGraph(AgentState)
    for name, fn in [("route", route), ("sql", sql), ("repair_sql", repair_sql), ("rag", rag),
                     ("synthesize", synthesize)]:
        g.add_node(name, fn)
    g.add_edge(START, "route")
    g.add_conditional_edges("route", after_route, ["sql", "rag"])
    g.add_conditional_edges("sql", after_sql, ["repair_sql", "rag", "synthesize"])
    g.add_conditional_edges("repair_sql", after_repair, ["sql", "rag", "synthesize"])
    g.add_edge("rag", "synthesize")
    g.add_edge("synthesize", END)
    return g.compile()


def _format_sources(sql_md: str | None, result: SQLResult | None, hits: list) -> str:
    """Number every piece of evidence so the model can cite it by id."""
    parts = []
    if sql_md is not None:
        parts.append(f"[S1] SQL over NBA.com game logs\nQuery: {result.sql}\n{sql_md}")
    for i, h in enumerate(hits, 1):
        m = h.metadata
        parts.append(f"[R{i}] {m['player']} - {m['report_title']} - {m['section']} (sources: {m['sources']})\n{h.text}")
    return "\n\n".join(parts) or "(no sources found)"


def _citations(state: AgentState) -> list[Citation]:
    draft, result, hits = state["draft"], state.get("sql_result"), state.get("hits") or []
    used = set(draft.used_sources) | set(re.findall(r"\[([SR]\d+)\]", draft.answer))
    cites = []
    if "S1" in used and result is not None:
        cites.append(Citation(id="S1", kind="sql", label="NBA.com game logs (SQLite)",
                              source=str(config.DB_PATH.relative_to(config.ROOT))
                              if config.DB_PATH.is_relative_to(config.ROOT) else str(config.DB_PATH),
                              sql=result.sql))
    for i, h in enumerate(hits, 1):
        if f"R{i}" in used:
            m = h.metadata
            cites.append(Citation(id=f"R{i}", kind="report", label=f"{m['player']} - {m['report_title']} - {m['section']}",
                                  source=m["source_path"], chunk_id=h.chunk_id))
    return cites


class Agent:
    """Convenience wrapper: compile once, then ``agent.ask(question)``."""

    def __init__(self, brain: Brain | None = None, **kwargs):
        self.brain = brain or default_brain()
        self.graph = build_graph(self.brain, **kwargs)

    @property
    def mode(self) -> str:
        """Which brain answers by default: "claude" or "offline" (a failed call can still fall back)."""
        return self.brain.name

    def ask(self, question: str) -> AgentResponse:
        start = time.perf_counter()
        state = self.graph.invoke({"question": question})
        plan: Plan = state["plan"]
        return AgentResponse(
            question=question,
            answer=state["draft"].answer,
            route=plan.route,
            players=plan.players,
            citations=_citations(state),
            sql=state.get("sql_history", []),
            mode=state["mode"],
            latency_ms=round((time.perf_counter() - start) * 1000, 1),
            timings_ms=state.get("timings_ms", {}),
            warnings=state.get("warnings", []),
        )
