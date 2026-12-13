"""Load regular-season game logs for the configured players into SQLite.

Two sources produce the same normalized rows:

* ``nba_api`` (default): calls stats.nba.com's PlayerGameLog endpoint per
  player and season. Needs network access to stats.nba.com.
* ``mirror``: reads the public CSV export of NBA.com box scores at
  https://github.com/NocturneBear/NBA-Data-2010-2024 (covers 2010-11 to 2023-24).
  Use it where stats.nba.com is blocked, such as CI or some cloud machines.

Usage:
    nba-ingest                          # nba_api, seasons from config.SEASONS
    nba-ingest --source mirror
    nba-ingest --seasons 2023-24 2024-25
"""
from __future__ import annotations

import argparse
import csv
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Iterable, Iterator

from nba_agent import config
from nba_agent.data.db import connect, init_db, upsert_logs
from nba_agent.players import Player, get_players

MIRROR_BASE = "https://raw.githubusercontent.com/NocturneBear/NBA-Data-2010-2024/main"
MIRROR_BOX_FILES = [f"regular_season_box_scores_2010_2024_part_{i}.csv" for i in (1, 2, 3)]
MIRROR_TOTALS_FILE = "regular_season_totals_2010_2024.csv"


def parse_minutes(value: str | float | int | None) -> float:
    """'34:12' -> 34.2; numeric values pass through; blank -> 0."""
    if value in (None, ""):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if ":" in value:
        mins, secs = value.split(":", 1)
        return round(int(mins) + int(secs) / 60, 2)
    return float(value)


def parse_matchup(matchup: str) -> tuple[str, str, int]:
    """'BOS vs. NYK' -> ('BOS', 'NYK', 1); 'BOS @ NYK' -> ('BOS', 'NYK', 0)."""
    if " vs. " in matchup:
        team, opp = matchup.split(" vs. ")
        return team.strip(), opp.strip(), 1
    team, opp = matchup.split(" @ ")
    return team.strip(), opp.strip(), 0


def normalize_game_id(game_id: str | int) -> str:
    return str(game_id).zfill(10)


def _row(player_id: int, game_id, season: str, game_date: str, matchup: str, wl, minutes,
         stats: dict, plus_minus, source: str) -> dict:
    team, opponent, is_home = parse_matchup(matchup)
    return {
        "player_id": player_id,
        "game_id": normalize_game_id(game_id),
        "season": season,
        "game_date": game_date,
        "team": team,
        "opponent": opponent,
        "is_home": is_home,
        "wl": wl or None,
        "minutes": parse_minutes(minutes),
        **{k: int(float(stats[k] or 0)) for k in (
            "fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb", "reb",
            "ast", "stl", "blk", "tov", "pf", "pts")},
        "plus_minus": None if plus_minus in (None, "") else int(float(plus_minus)),
        "source": source,
    }


# --- nba_api -----------------------------------------------------------------

def fetch_nba_api(roster: Iterable[Player], seasons: Iterable[str], pause: float = 0.8) -> Iterator[dict]:
    from nba_api.stats.endpoints import playergamelog

    for player in roster:
        for season in seasons:
            df = playergamelog.PlayerGameLog(
                player_id=player.player_id, season=season, season_type_all_star="Regular Season", timeout=30
            ).get_data_frames()[0]
            for r in df.to_dict("records"):
                yield _row(
                    player.player_id, r["Game_ID"], season,
                    datetime.strptime(r["GAME_DATE"].title(), "%b %d, %Y").date().isoformat(),
                    r["MATCHUP"], r["WL"], r["MIN"],
                    {"fgm": r["FGM"], "fga": r["FGA"], "fg3m": r["FG3M"], "fg3a": r["FG3A"],
                     "ftm": r["FTM"], "fta": r["FTA"], "oreb": r["OREB"], "dreb": r["DREB"],
                     "reb": r["REB"], "ast": r["AST"], "stl": r["STL"], "blk": r["BLK"],
                     "tov": r["TOV"], "pf": r["PF"], "pts": r["PTS"]},
                    r["PLUS_MINUS"], "nba_api",
                )
            time.sleep(pause)  # stats.nba.com rate-limits aggressive clients


# --- mirror CSVs ---------------------------------------------------------------

def download_mirror(raw_dir: Path = config.RAW_DIR) -> Path:
    raw_dir.mkdir(parents=True, exist_ok=True)
    for name in [*MIRROR_BOX_FILES, MIRROR_TOTALS_FILE]:
        target = raw_dir / name
        if not target.exists():
            print(f"downloading {name}")
            urllib.request.urlretrieve(f"{MIRROR_BASE}/{name}", target)
    return raw_dir


def read_mirror(raw_dir: Path, roster: Iterable[Player], seasons: Iterable[str]) -> Iterator[dict]:
    ids = {p.player_id for p in roster}
    seasons = set(seasons)
    # Team totals carry the W/L result, keyed by (game_id, team_id).
    results: dict[tuple[str, str], str] = {}
    with open(raw_dir / MIRROR_TOTALS_FILE, newline="") as f:
        for r in csv.DictReader(f):
            if r["SEASON_YEAR"] in seasons:
                results[(normalize_game_id(r["GAME_ID"]), r["TEAM_ID"])] = r["WL"]
    for name in MIRROR_BOX_FILES:
        with open(raw_dir / name, newline="") as f:
            for r in csv.DictReader(f):
                if r["season_year"] not in seasons or int(r["personId"]) not in ids:
                    continue
                if not r["minutes"] or parse_minutes(r["minutes"]) == 0:
                    continue  # DNP / inactive
                game_id = normalize_game_id(r["gameId"])
                yield _row(
                    int(r["personId"]), game_id, r["season_year"], r["game_date"][:10], r["matchup"],
                    results.get((game_id, r["teamId"])), r["minutes"],
                    {"fgm": r["fieldGoalsMade"], "fga": r["fieldGoalsAttempted"],
                     "fg3m": r["threePointersMade"], "fg3a": r["threePointersAttempted"],
                     "ftm": r["freeThrowsMade"], "fta": r["freeThrowsAttempted"],
                     "oreb": r["reboundsOffensive"], "dreb": r["reboundsDefensive"],
                     "reb": r["reboundsTotal"], "ast": r["assists"], "stl": r["steals"],
                     "blk": r["blocks"], "tov": r["turnovers"], "pf": r["foulsPersonal"],
                     "pts": r["points"]},
                    r["plusMinusPoints"], "nba_com_mirror",
                )


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", choices=("nba_api", "mirror"), default="nba_api")
    ap.add_argument("--seasons", nargs="+", default=list(config.SEASONS))
    ap.add_argument("--raw-dir", type=Path, default=config.RAW_DIR)
    ap.add_argument("--db", type=Path, default=config.DB_PATH)
    args = ap.parse_args(argv)

    roster = get_players()
    if args.source == "nba_api":
        rows = fetch_nba_api(roster, args.seasons)
    else:
        rows = read_mirror(download_mirror(args.raw_dir), roster, args.seasons)

    with connect(args.db) as conn:
        init_db(conn)
        conn.execute("DELETE FROM player_game_logs")  # full refresh keeps the roster and DB in sync
        n = upsert_logs(conn, rows)
        per_player = conn.execute(
            "SELECT p.name, COUNT(g.game_id) n FROM players p LEFT JOIN player_game_logs g USING (player_id) "
            "GROUP BY p.player_id ORDER BY n"
        ).fetchall()
    print(f"loaded {n} game logs for {len(roster)} players into {args.db}")
    for r in per_player:
        print(f"  {r['name']:<26} {r['n']}")


if __name__ == "__main__":
    main()
