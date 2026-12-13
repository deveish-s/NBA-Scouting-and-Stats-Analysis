"""Offline brain: a keyword router, SQL templates and a template answer.

This runs when no Anthropic credentials are available (and in tests). It is
deliberately simple. Its job is to make the agent runnable end to end and to
give the routing tests a deterministic baseline; Claude does the real routing
when it's available.

Routing rule: score the question for *stat* words (averages, "how many", "led
the league", "79 games") and *scouting* words (how, why, scheme, role,
strengths). Both -> "both", stats only -> "sql", otherwise "rag". If a stats
route has no SQL template that fits, fall back to "rag" rather than guess.
"""
from __future__ import annotations

import re

from nba_agent.agent.entities import find_opponent, find_players
from nba_agent.agent.models import Draft, Plan

_STAT = re.compile(
    r"\b(averag\w*|per game|ppg|rpg|apg|stat line|stats|how many|number of|most|fewest|least|highest|lowest|"
    r"led|leads|lead the|top \d+|rank\w*|record|percentage|pct|true shooting|ts%|triple[- ]doubles?|"
    r"double[- ]doubles?|career[- ]high|season[- ]high|last \d+ games|\d+ games|games played|splits?|"
    r"home vs|home and road|on the road|vs\.?|versus|year[- ]over[- ]year|go down|go up|went (up|down)|"
    r"change between|compare|\d+-point)\b",
    re.I,
)
_SCOUT = re.compile(
    r"\b(how does|how do|how did|how bad|how good|why|what kind|what moves|what injur\w*|injur\w*|scheme|role|fit|"
    r"strength\w*|weakness\w*|improve|guard(ing)? him|defend\w*|defense|defensive|strategy|game plan|"
    r"create|creating|style|tell me about|scouting|can .+ shoot|is .+ a good|rim protector|switch\w*|"
    r"spacing|passer|playmak\w*|limitations?|tendenc\w*|after the|player of the year)\b",
    re.I,
)

_STAT_COLUMNS = [  # (pattern, view column, label); first match wins
    (r"three|3-point|3pt|3p%|from deep", "fg3_pct", "3P%"),
    (r"free[- ]throw|ft%", "ft_pct", "FT%"),
    (r"true shooting|ts%|efficien", "ts_pct", "TS%"),
    (r"field[- ]goal|fg%", "fg_pct", "FG%"),
    (r"assist", "apg", "assists per game"),
    (r"rebound|boards", "rpg", "rebounds per game"),
    (r"block", "bpg", "blocks per game"),
    (r"steal", "spg", "steals per game"),
    (r"turnover", "tpg", "turnovers per game"),
    (r"minute", "mpg", "minutes per game"),
    (r"\bwins?\b|record", "wins", "wins"),
    (r"point|scor", "ppg", "points per game"),
]

_SEASON = re.compile(r"\b(20\d\d)[-–/](\d\d)\b")
_AVG_COLS = "name, season, games, mpg, ppg, rpg, apg, spg, bpg, tpg, fg_pct, fg3_pct, ft_pct, ts_pct, wins"


def _season(q: str) -> str | None:
    """The one season a question names, or None (no season, or a comparison of two)."""
    seasons = {f"{a}-{b}" for a, b in _SEASON.findall(q)}
    return seasons.pop() if len(seasons) == 1 else None


def _stat_column(q: str) -> tuple[str, str] | None:
    for pat, col, label in _STAT_COLUMNS:
        if re.search(pat, q, re.I):
            return col, label
    return None


def _ids(players: list[str]) -> str:
    return ", ".join(f"'{s}'" for s in players)  # slugs come from the roster, never from the user


def template_sql(q: str, players: list[str]) -> str | None:
    """Pick a SQL template for a stats question, or None if none fits."""
    season = _season(q)
    season_filter = f" AND season = '{season}'" if season else ""
    who = f"player_id IN (SELECT player_id FROM players WHERE slug IN ({_ids(players)}))" if players else ""

    # "played 79 games in back-to-back seasons"
    m = re.search(r"(\d+)\+? games", q)
    if m and not re.search(r"last \d+ games", q, re.I) and not players:
        n = int(m.group(1))
        if re.search(r"back[- ]to[- ]back|both seasons|each season|two (straight|years|seasons)|running", q, re.I):
            return (f"SELECT name, GROUP_CONCAT(season || ': ' || games, ', ') AS games_by_season "
                    f"FROM player_season_averages GROUP BY player_id HAVING MIN(games) >= {n} "
                    f"AND COUNT(*) = 2 ORDER BY name")
        return (f"SELECT name, season, games FROM player_season_averages WHERE games >= {n}{season_filter} "
                f"ORDER BY games DESC, name")

    if players and re.search(r"last (\d+) games", q, re.I):
        n = int(re.search(r"last (\d+) games", q, re.I).group(1))
        return (f"SELECT p.name, g.game_date, g.opponent, g.wl, g.minutes, g.pts, g.reb, g.ast, g.fgm, g.fga "
                f"FROM player_game_logs g JOIN players p USING (player_id) WHERE p.slug IN ({_ids(players)}) "
                f"ORDER BY g.game_date DESC LIMIT {n * len(players)}")

    if players and re.search(r"triple[- ]doubles?", q, re.I):
        return (f"SELECT p.name, g.season, COUNT(*) AS triple_doubles FROM player_game_logs g JOIN players p "
                f"USING (player_id) WHERE p.slug IN ({_ids(players)}) AND g.pts >= 10 AND g.reb >= 10 "
                f"AND g.ast >= 10{season_filter.replace('season', 'g.season')} GROUP BY p.name, g.season")

    if players and re.search(r"career[- ]high|season[- ]high|best (scoring )?games?|\d+-point game|top scoring", q, re.I):
        return (f"SELECT p.name, g.game_date, g.opponent, g.pts, g.reb, g.ast, g.fgm || '/' || g.fga AS fg "
                f"FROM player_game_logs g JOIN players p USING (player_id) WHERE p.slug IN ({_ids(players)})"
                f"{season_filter.replace('season', 'g.season')} ORDER BY g.pts DESC LIMIT 5")

    if players and re.search(r"\bhome\b|\broad\b|\baway\b", q, re.I):
        return (f"SELECT p.name, g.season, CASE g.is_home WHEN 1 THEN 'home' ELSE 'road' END AS venue, "
                f"COUNT(*) AS games, ROUND(AVG(g.pts), 1) AS ppg, SUM(g.wl = 'W') AS wins "
                f"FROM player_game_logs g JOIN players p USING (player_id) WHERE p.slug IN ({_ids(players)})"
                f"{season_filter.replace('season', 'g.season')} GROUP BY p.name, g.season, venue")

    opp = find_opponent(q)
    if players and opp:
        return (f"SELECT p.name, g.opponent, g.season, COUNT(*) AS games, ROUND(AVG(g.pts), 1) AS ppg, "
                f"ROUND(AVG(g.reb), 1) AS rpg, ROUND(AVG(g.ast), 1) AS apg, SUM(g.wl = 'W') AS wins "
                f"FROM player_game_logs g JOIN players p USING (player_id) WHERE p.slug IN ({_ids(players)}) "
                f"AND g.opponent = '{opp}' GROUP BY p.name, g.opponent, g.season")

    if players:
        return f"SELECT {_AVG_COLS} FROM player_season_averages WHERE {who}{season_filter} ORDER BY name, season"

    col = _stat_column(q)
    if col and re.search(r"\b(led|leads?|most|highest|best|top|fewest|least|lowest|who)\b", q, re.I):
        order = "ASC" if re.search(r"\b(fewest|least|lowest)\b", q, re.I) else "DESC"
        season = season or "2023-24"
        return (f"SELECT name, season, games, {col[0]} FROM player_season_averages WHERE season = '{season}' "
                f"ORDER BY {col[0]} {order} LIMIT 5")
    return None


def rule_plan(question: str) -> Plan:
    players = find_players(question)
    stat = bool(_STAT.search(question) or find_opponent(question))
    scout = bool(_SCOUT.search(question))
    route = "both" if stat and scout else "sql" if stat else "rag"
    sql = template_sql(question, players) if route != "rag" else None
    reasoning = f"keyword router: stat words={stat}, scouting words={scout}"
    if route != "rag" and sql is None:
        route, reasoning = "rag", reasoning + "; no SQL template fits, so search the reports"
    return Plan(route=route, players=players, sql=sql,
                search_query=question if route != "sql" else None, reasoning=reasoning)


def _body(text: str) -> str:
    """Drop the 'Player | Report | Section' header line that chunking adds."""
    return text.split("\n", 1)[1].strip() if "\n" in text else text


def template_answer(question: str, sql_markdown: str | None, hits: list) -> Draft:
    parts, used = [], []
    if sql_markdown is not None:
        parts.append(f"From the game logs [S1]:\n\n{sql_markdown}")
        used.append("S1")
    if hits:
        lines = [f"- {_body(h.text)} [R{i}]" for i, h in enumerate(hits[:3], 1)]
        parts.append("From the scouting reports:\n" + "\n".join(lines))
        used += [f"R{i}" for i in range(1, min(3, len(hits)) + 1)]
    if not parts:
        parts.append("I couldn't find anything in the game logs or the scouting reports that answers this.")
    return Draft(answer="\n\n".join(parts), used_sources=used)
