"""A read-only SQL tool the agent can call with model-written queries.

The model writes the SQL, so treat it as untrusted input. Four layers keep it safe:

1. ``validate_sql``: exactly one statement, and it must start with SELECT or WITH.
2. The connection is opened with ``mode=ro``, so SQLite itself refuses writes.
3. ``sqlite3.set_authorizer`` allows only read actions (SELECT, READ, FUNCTION,
   RECURSIVE). ATTACH, PRAGMA, INSERT and friends are denied before they run.
4. A progress handler aborts queries that run longer than ``timeout_s``, and
   results are capped at ``max_rows``.

Layer 1 gives a clear error message; layers 2-3 are the real guarantee, because
string checks alone can be fooled.
"""
from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path

from nba_agent import config
from nba_agent.data import db

MAX_ROWS = 200
TIMEOUT_S = 2.0

_ALLOWED_ACTIONS = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}
if hasattr(sqlite3, "SQLITE_RECURSIVE"):
    _ALLOWED_ACTIONS.add(sqlite3.SQLITE_RECURSIVE)

# Functions that could touch files or the process are blocked even inside SELECT.
_BLOCKED_FUNCTIONS = {"load_extension", "readfile", "writefile", "edit", "fts3_tokenizer"}


class UnsafeSQLError(ValueError):
    """The query was rejected before it ran."""


@dataclass
class SQLResult:
    sql: str
    columns: list[str] = field(default_factory=list)
    rows: list[list] = field(default_factory=list)
    truncated: bool = False
    error: str | None = None
    elapsed_ms: float = 0.0

    @property
    def ok(self) -> bool:
        return self.error is None

    def as_markdown(self, limit: int = 25) -> str:
        """Render as a markdown table: the form the synthesis prompt reads."""
        if self.error:
            return f"(query failed: {self.error})"
        if not self.rows:
            return "(no rows)"
        head = "| " + " | ".join(self.columns) + " |\n|" + "---|" * len(self.columns)
        body = "\n".join("| " + " | ".join("" if v is None else str(v) for v in r) + " |" for r in self.rows[:limit])
        more = f"\n({len(self.rows) - limit} more rows)" if len(self.rows) > limit else ""
        return f"{head}\n{body}{more}"


def _strip_comments(sql: str) -> str:
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    return re.sub(r"--[^\n]*", " ", sql)


def validate_sql(sql: str) -> str:
    """Return the cleaned query or raise UnsafeSQLError."""
    cleaned = _strip_comments(sql).strip().rstrip(";").strip()
    if not cleaned:
        raise UnsafeSQLError("empty query")
    # A ';' left after stripping the trailing one means a second statement.
    # (A ';' inside a string literal is also rejected; that's an acceptable false positive.)
    if ";" in cleaned:
        raise UnsafeSQLError("only one statement is allowed")
    first = cleaned.split(None, 1)[0].upper()
    if first not in {"SELECT", "WITH"}:
        raise UnsafeSQLError(f"only SELECT queries are allowed, got {first}")
    return cleaned


def _authorizer(action, arg1, arg2, dbname, source):
    if action == sqlite3.SQLITE_FUNCTION and (arg2 or "").lower() in _BLOCKED_FUNCTIONS:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK if action in _ALLOWED_ACTIONS else sqlite3.SQLITE_DENY


def run_sql(sql: str, db_path: Path | str = config.DB_PATH, max_rows: int = MAX_ROWS,
            timeout_s: float = TIMEOUT_S) -> SQLResult:
    """Run one read-only query. Never raises: errors come back in ``SQLResult.error``
    so the agent can report them (or ask the model to fix the query)."""
    start = time.perf_counter()
    result = SQLResult(sql=sql)
    try:
        cleaned = validate_sql(sql)
        with db.connect(db_path, read_only=True) as conn:
            conn.set_authorizer(_authorizer)
            deadline = start + timeout_s
            # Called every 10k VM steps; a non-zero return aborts the query.
            conn.set_progress_handler(lambda: int(time.perf_counter() > deadline), 10_000)
            cur = conn.execute(cleaned)
            result.columns = [d[0] for d in cur.description or []]
            rows = cur.fetchmany(max_rows + 1)
            result.truncated = len(rows) > max_rows
            result.rows = [list(r) for r in rows[:max_rows]]
    except UnsafeSQLError as e:
        result.error = f"rejected: {e}"
    except sqlite3.DatabaseError as e:
        msg = str(e)
        if msg == "interrupted":
            msg = f"query exceeded {timeout_s}s time limit"
        result.error = msg
    result.elapsed_ms = round((time.perf_counter() - start) * 1000, 1)
    return result


def describe_schema(db_path: Path | str = config.DB_PATH) -> str:
    """The CREATE statements for tables and views, read from the database itself,
    so the prompt can never drift from the real schema."""
    with db.connect(db_path, read_only=True) as conn:
        rows = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type IN ('table', 'view') AND sql IS NOT NULL ORDER BY type, name"
        ).fetchall()
        seasons = [r[0] for r in conn.execute("SELECT DISTINCT season FROM player_game_logs ORDER BY season")]
    return "\n\n".join(r[0] for r in rows) + f"\n\n-- seasons in the data: {', '.join(seasons)}"
