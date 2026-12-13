"""SQLite helpers shared by ingestion, the agent's SQL tool and tests."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable, Iterator

from nba_agent import config
from nba_agent.players import get_players

SCHEMA_PATH = Path(__file__).with_name("schema.sql")

LOG_COLUMNS = (
    "player_id", "game_id", "season", "game_date", "team", "opponent", "is_home", "wl",
    "minutes", "fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb", "reb",
    "ast", "stl", "blk", "tov", "pf", "pts", "plus_minus", "source",
)


@contextmanager
def connect(db_path: Path | str = config.DB_PATH, read_only: bool = False) -> Iterator[sqlite3.Connection]:
    db_path = Path(db_path)
    if read_only:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    else:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        if not read_only:
            conn.commit()
    finally:
        conn.close()


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_PATH.read_text())
    conn.executemany(
        "INSERT OR REPLACE INTO players (player_id, name, slug, team, position) VALUES (?, ?, ?, ?, ?)",
        [(p.player_id, p.name, p.slug, p.team, p.position) for p in get_players()],
    )


def upsert_logs(conn: sqlite3.Connection, rows: Iterable[dict]) -> int:
    placeholders = ", ".join("?" for _ in LOG_COLUMNS)
    sql = f"INSERT OR REPLACE INTO player_game_logs ({', '.join(LOG_COLUMNS)}) VALUES ({placeholders})"
    data = [tuple(r[c] for c in LOG_COLUMNS) for r in rows]
    conn.executemany(sql, data)
    return len(data)
