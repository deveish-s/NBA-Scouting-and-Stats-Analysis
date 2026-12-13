"""Generate the data-driven "2023-24 Season Review" report for every player.

Every number in these reports is computed from data/nba.sqlite, so the
season reviews are reproducible: re-run this after re-ingesting.

    python scripts/generate_season_reviews.py
"""
from __future__ import annotations

import sqlite3

from nba_agent import config
from nba_agent.players import get_players

SEASON, PREV = "2023-24", "2022-23"


def pct(x):
    return "n/a" if x is None else f"{x * 100:.1f}%"


def signed(x):
    return f"{x:+.1f}"


def review(conn: sqlite3.Connection, p) -> str:
    one = lambda sql, *a: conn.execute(sql, (p.player_id, *a)).fetchone()
    cur = one("SELECT * FROM player_season_averages WHERE player_id=? AND season=?", SEASON)
    prev = one("SELECT * FROM player_season_averages WHERE player_id=? AND season=?", PREV)
    agg = one("""SELECT SUM(pts>=30) g30, SUM(pts>=40) g40, SUM(pts<15) under15,
                 ROUND(AVG(fg3a),1) fg3a, ROUND(AVG(fta),1) fta, ROUND(AVG(oreb),1) oreb,
                 ROUND(AVG(dreb),1) dreb, ROUND(AVG(pf),1) pf, ROUND(AVG(plus_minus),1) pm,
                 SUM((pts>=10)+(reb>=10)+(ast>=10)+(stl>=10)+(blk>=10)>=3) td,
                 SUM((pts>=10)+(reb>=10)+(ast>=10)+(stl>=10)+(blk>=10)>=2) dd,
                 MAX(pts) maxpts, MAX(reb) maxreb, MAX(ast) maxast
                 FROM player_game_logs WHERE player_id=? AND season=?""", SEASON)
    split = {r["is_home"]: r for r in conn.execute(
        """SELECT is_home, COUNT(*) n, ROUND(AVG(pts),1) ppg, ROUND(1.0*SUM(fgm)/SUM(fga),3) fg
           FROM player_game_logs WHERE player_id=? AND season=? GROUP BY is_home""", (p.player_id, SEASON))}
    wl = {r["wl"]: r for r in conn.execute(
        """SELECT wl, COUNT(*) n, ROUND(AVG(pts),1) ppg, ROUND(AVG(ast),1) apg,
           ROUND(1.0*SUM(pts)/(2*(SUM(fga)+0.44*SUM(fta))),3) ts
           FROM player_game_logs WHERE player_id=? AND season=? GROUP BY wl""", (p.player_id, SEASON))}
    best = conn.execute(
        """SELECT game_date, opponent, is_home, wl, pts, reb, ast, fgm, fga FROM player_game_logs
           WHERE player_id=? AND season=? ORDER BY pts DESC, game_date LIMIT 3""", (p.player_id, SEASON)).fetchall()
    halves = conn.execute(
        """WITH g AS (SELECT pts, ROW_NUMBER() OVER (ORDER BY game_date) rn, COUNT(*) OVER () n
           FROM player_game_logs WHERE player_id=? AND season=?)
           SELECT ROUND(AVG(CASE WHEN rn <= n/2 THEN pts END),1), ROUND(AVG(CASE WHEN rn > n/2 THEN pts END),1) FROM g""",
        (p.player_id, SEASON)).fetchone()
    sd = one("""SELECT ROUND(SQRT(AVG(pts*pts) - AVG(pts)*AVG(pts)),1) FROM player_game_logs
                WHERE player_id=? AND season=?""", SEASON)[0]

    first = p.name.split()[-1]
    if prev and prev["games"] >= 20:
        yoy = (f"Compared with {PREV} ({prev['games']} games), {first}'s scoring moved {signed(cur['ppg'] - prev['ppg'])} "
               f"points per game ({prev['ppg']} to {cur['ppg']}), rebounding {signed(cur['rpg'] - prev['rpg'])} "
               f"and assists {signed(cur['apg'] - prev['apg'])}. True shooting went from {pct(prev['ts_pct'])} to "
               f"{pct(cur['ts_pct'])} and three-point accuracy from {pct(prev['fg3_pct'])} to {pct(cur['fg3_pct'])}. "
               f"Availability changed from {prev['games']} to {cur['games']} games played.")
    elif prev:
        yoy = (f"{first} played only {prev['games']} games in {PREV}, so a year-over-year comparison is unreliable. "
               f"In that small sample he averaged {prev['ppg']} points, {prev['rpg']} rebounds and {prev['apg']} assists "
               f"on {pct(prev['ts_pct'])} true shooting, against {cur['ppg']}/{cur['rpg']}/{cur['apg']} in {SEASON}.")
    else:
        yoy = (f"{SEASON} was {first}'s rookie season, so there is no prior NBA season to compare against. "
               f"The baseline for future comparisons is {cur['ppg']} points, {cur['rpg']} rebounds and {cur['apg']} assists "
               f"on {pct(cur['ts_pct'])} true shooting.")

    best_lines = "\n".join(
        f"- {b['game_date']} {'vs' if b['is_home'] else 'at'} {b['opponent']} ({b['wl']}): {b['pts']} points, "
        f"{b['reb']} rebounds, {b['ast']} assists on {b['fgm']}-of-{b['fga']} shooting" for b in best)
    w, l = wl.get("W"), wl.get("L")
    h, a = split.get(1), split.get(0)

    return f"""---
player: {p.name}
report_id: season-review-2023-24
title: 2023-24 Season Review
date: 2024-06-30
author: Generated from data/nba.sqlite by scripts/generate_season_reviews.py
sources:
  - "NBA.com regular-season box scores {PREV} and {SEASON} (data/nba.sqlite, table player_game_logs)"
---
# {p.name}: 2023-24 Season Review

## Season Stat Line
In the {SEASON} regular season {p.name} ({p.team}, {p.position}) played {cur['games']} games at {cur['mpg']} minutes per game,
averaging {cur['ppg']} points, {cur['rpg']} rebounds, {cur['apg']} assists, {cur['spg']} steals and {cur['bpg']} blocks
with {cur['tpg']} turnovers. He shot {pct(cur['fg_pct'])} from the field, {pct(cur['fg3_pct'])} from three and
{pct(cur['ft_pct'])} from the line, for a true shooting percentage of {pct(cur['ts_pct'])}. His team went
{cur['wins']}-{cur['games'] - cur['wins']} in games he played, with an average plus-minus of {signed(agg['pm'])}.

## Year-over-Year Trend
{yoy}

## Scoring Distribution and Shot Diet
{first} scored 30 or more points {agg['g30']} times and 40 or more {agg['g40']} times, and was held under 15 points in
{agg['under15']} games. His game-to-game scoring standard deviation was {sd} points, and his season high was {agg['maxpts']}.
He averaged {agg['fg3a']} three-point attempts and {agg['fta']} free-throw attempts per game, and {agg['oreb']} offensive
and {agg['dreb']} defensive rebounds. He recorded {agg['dd']} double-doubles and {agg['td']} triple-doubles, with
single-game highs of {agg['maxreb']} rebounds and {agg['maxast']} assists. He averaged {agg['pf']} personal fouls.

## Wins, Losses and Home/Away Splits
In wins ({w['n'] if w else 0} games) he averaged {w['ppg'] if w else 'n/a'} points and {w['apg'] if w else 'n/a'} assists on
{pct(w['ts'] if w else None)} true shooting. In losses ({l['n'] if l else 0} games) he averaged {l['ppg'] if l else 'n/a'} points
and {l['apg'] if l else 'n/a'} assists on {pct(l['ts'] if l else None)} true shooting. At home he averaged {h['ppg'] if h else 'n/a'}
points on {pct(h['fg'] if h else None)} field-goal shooting over {h['n'] if h else 0} games; on the road, {a['ppg'] if a else 'n/a'}
points on {pct(a['fg'] if a else None)} over {a['n'] if a else 0} games. By date, he averaged {halves[0]} points over the first half of
his season and {halves[1]} over the second half.

## Top Scoring Games
{best_lines}
"""


def main() -> None:
    with sqlite3.connect(config.DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        for p in get_players():
            out = config.REPORTS_DIR / p.slug / "season-review-2023-24.md"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(review(conn, p))
    print(f"wrote {len(get_players())} season reviews to {config.REPORTS_DIR}")


if __name__ == "__main__":
    main()
