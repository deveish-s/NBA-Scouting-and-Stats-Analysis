"""The two model calls the agent makes, behind one small interface.

``Brain`` has three methods: ``plan`` (route the question and write SQL),
``repair_sql`` (fix a query that failed), and ``synthesize`` (write the answer).
There are two implementations:

- ``ClaudeBrain`` calls Claude through the official ``anthropic`` SDK with
  structured outputs, so each reply is parsed straight into a Pydantic model.
- ``OfflineBrain`` uses the keyword router and templates in ``offline.py``.

The graph only knows about ``Brain``, so tests can pass in a fake one and the
agent runs the same way with or without an API key.

Latency budget: the step-5 target is under 4 s per question. Planning and SQL
writing share one call, so a "both" question costs two model calls in total.
Effort is "low" by default because routing and short grounded answers don't need
deep reasoning; raise it with NBA_LLM_EFFORT if answers get sloppy.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Protocol

from nba_agent.agent.models import Draft, Plan
from nba_agent.agent.offline import rule_plan, template_answer

MODEL = os.getenv("NBA_LLM_MODEL", "claude-opus-5-5")
EFFORT = os.getenv("NBA_LLM_EFFORT", "low")
MAX_TOKENS = int(os.getenv("NBA_LLM_MAX_TOKENS", "4000"))
# Per-call HTTP timeout and retries. The SDK defaults (10 minutes, 2 retries) suit batch jobs,
# not an API with a latency target: a stuck call should fail fast so the node falls back offline.
TIMEOUT_S = float(os.getenv("NBA_LLM_TIMEOUT", "20"))
MAX_RETRIES = int(os.getenv("NBA_LLM_MAX_RETRIES", "1"))


class Brain(Protocol):
    name: str

    def plan(self, question: str, schema: str, roster: str, hint_players: list[str]) -> Plan: ...

    def repair_sql(self, question: str, schema: str, sql: str, error: str) -> str | None: ...

    def synthesize(self, question: str, sources: str, sql_markdown: str | None, hits: list) -> Draft: ...


class OfflineBrain:
    name = "offline"

    def plan(self, question, schema, roster, hint_players):
        return rule_plan(question)

    def repair_sql(self, question, schema, sql, error):
        return None  # templates don't produce broken SQL, and there's nothing to repair them with

    def synthesize(self, question, sources, sql_markdown, hits):
        return template_answer(question, sql_markdown, hits)


PLAN_SYSTEM = """You route questions for an NBA scouting and stats assistant that covers 20 players \
in the 2022-23 and 2023-24 regular seasons. There are two data sources:

1. A SQLite database of per-game box scores (schema below). Use it for numbers: averages, \
totals, counts, rankings, splits, specific games, comparisons across players.
2. 60 scouting reports (3 per player: offense, defense, and a 2023-24 season review). \
Use them for qualitative questions: role, skills, tendencies, scheme, injuries, how to defend.

Choose a route:
- "sql": the answer is a number or a list that the database can compute.
- "rag": the answer is explanation or opinion found in the reports.
- "both": the question needs numbers and explanation, OR it names no player and \
the database can identify who it means (e.g. "Which rookie led the league in blocks?": \
SQL finds the player, then the reports explain). SQL runs first, and the players it \
returns are used to filter the report search.

Rules for SQL:
- One SQLite SELECT statement. No other statement types.
- Prefer the player_season_averages view for season-level numbers; it has weighted percentages.
- Filter players by players.slug or player_season_averages.name, using the roster below.
- Include the player name column in results. LIMIT lists to 25 rows.
- Percentages are fractions (0.583 means 58.3%).

players: list the roster slugs the question is about (empty if it names none). \
search_query: a short standalone search phrase for the reports (use full player names), or null for "sql"."""

SYNTH_SYSTEM = """You are an NBA scouting analyst. Answer the question using ONLY the numbered \
sources provided. Put a marker like [S1] or [R2] after every claim that uses a source. \
If the sources don't answer the question, say so plainly instead of guessing. \
Format percentages like 58.3%. Keep the answer under 150 words unless the question asks for a list. \
Some scouting reports are AI-drafted; that's fine to rely on, but don't invent facts beyond them. \
In used_sources, list every source id you cited."""


def _has_credentials() -> bool:
    if os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN") or os.getenv("ANTHROPIC_PROFILE"):
        return True
    return (Path.home() / ".config" / "anthropic").exists()  # `ant auth login` profile


class ClaudeBrain:
    name = "claude"

    def __init__(self, client=None, model: str = MODEL, effort: str = EFFORT):
        import anthropic

        self.client = client or anthropic.Anthropic(timeout=TIMEOUT_S, max_retries=MAX_RETRIES)
        self.model, self.effort = model, effort

    def _parse(self, system: str, user: str, output_format):
        # beta endpoint for server-side refusal fallbacks: if a safety classifier
        # declines, the API retries on a fallback model inside the same call.
        resp = self.client.beta.messages.parse(
            model=self.model,
            max_tokens=MAX_TOKENS,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_config={"effort": self.effort},
            output_format=output_format,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        if resp.stop_reason == "refusal":
            raise RuntimeError("Claude declined the request")
        if resp.parsed_output is None:
            raise RuntimeError(f"no structured output (stop_reason={resp.stop_reason})")
        return resp.parsed_output

    def plan(self, question, schema, roster, hint_players):
        system = f"{PLAN_SYSTEM}\n\n<schema>\n{schema}\n</schema>\n\n<roster>\n{roster}\n</roster>"
        hint = f"\n\n(Name matching found these roster players: {', '.join(hint_players) or 'none'}.)"
        return self._parse(system, f"Question: {question}{hint}", Plan)

    def repair_sql(self, question, schema, sql, error):
        system = (f"{PLAN_SYSTEM}\n\n<schema>\n{schema}\n</schema>\n\n"
                  "A query you wrote failed. Return a corrected plan with the fixed SQL.")
        user = f"Question: {question}\n\nFailed SQL:\n{sql}\n\nError: {error}"
        return self._parse(system, user, Plan).sql

    def synthesize(self, question, sources, sql_markdown, hits):
        return self._parse(SYNTH_SYSTEM, f"<sources>\n{sources}\n</sources>\n\nQuestion: {question}", Draft)


def default_brain() -> Brain:
    """NBA_LLM=claude forces Claude, NBA_LLM=offline forces rules, "auto" (default)
    uses Claude when credentials are present."""
    choice = os.getenv("NBA_LLM", "auto").lower()
    if choice == "offline" or (choice == "auto" and not _has_credentials()):
        return OfflineBrain()
    return ClaudeBrain()
