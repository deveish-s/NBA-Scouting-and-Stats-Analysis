import sqlite3

import pytest

from nba_agent.agent.sql_tool import UnsafeSQLError, describe_schema, run_sql, validate_sql


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "t.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE players (player_id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE player_game_logs (player_id INTEGER, season TEXT, pts INTEGER);
        INSERT INTO players VALUES (1, 'A'), (2, 'B');
        INSERT INTO player_game_logs VALUES (1, '2023-24', 30), (2, '2023-24', 10);
    """)
    conn.commit()
    conn.close()
    return path


def test_select_runs(db):
    r = run_sql("SELECT name FROM players ORDER BY name", db_path=db)
    assert r.ok and r.columns == ["name"] and r.rows == [["A"], ["B"]]


def test_with_cte_allowed(db):
    assert run_sql("WITH x AS (SELECT 1 AS n) SELECT n FROM x", db_path=db).rows == [[1]]


@pytest.mark.parametrize("sql", [
    "DROP TABLE players",
    "DELETE FROM players",
    "UPDATE players SET name = 'x'",
    "INSERT INTO players VALUES (3, 'C')",
    "PRAGMA table_info(players)",
    "ATTACH DATABASE ':memory:' AS other",
    "SELECT 1; DROP TABLE players",
    "",
])
def test_non_select_rejected(db, sql):
    r = run_sql(sql, db_path=db)
    assert not r.ok
    assert run_sql("SELECT COUNT(*) FROM players", db_path=db).rows == [[2]]  # nothing changed


def test_write_hidden_in_cte_blocked_by_authorizer(db):
    # Passes the string check (starts with WITH) but the authorizer denies the DELETE.
    r = run_sql("WITH x AS (SELECT 1) DELETE FROM players", db_path=db)
    assert not r.ok
    assert run_sql("SELECT COUNT(*) FROM players", db_path=db).rows == [[2]]


def test_dangerous_function_blocked(db):
    assert "load_extension" in run_sql("SELECT load_extension('x')", db_path=db).error


def test_runaway_query_times_out(db):
    r = run_sql("WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c) SELECT COUNT(*) FROM c",
                db_path=db, timeout_s=0.2)
    assert not r.ok and "time limit" in r.error


def test_row_cap(db):
    r = run_sql("WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c WHERE x < 50) SELECT x FROM c",
                db_path=db, max_rows=10)
    assert len(r.rows) == 10 and r.truncated


def test_comments_stripped_and_trailing_semicolon_ok():
    assert validate_sql("-- note\nSELECT 1; ") == "SELECT 1"
    with pytest.raises(UnsafeSQLError):
        validate_sql("/* hide */ DELETE FROM players")


def test_markdown(db):
    md = run_sql("SELECT name, pts FROM players JOIN player_game_logs USING (player_id) ORDER BY pts DESC",
                 db_path=db).as_markdown()
    assert md.splitlines()[0] == "| name | pts |" and "| A | 30 |" in md


def test_describe_schema(db):
    s = describe_schema(db)
    assert "CREATE TABLE players" in s and "2023-24" in s
