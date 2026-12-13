"""Player roster, loaded from config/players.yaml."""
from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

from nba_agent import config

PLAYERS_FILE = Path(os.getenv("NBA_PLAYERS_FILE", config.ROOT / "config" / "players.yaml"))


@dataclass(frozen=True)
class Player:
    player_id: int
    name: str
    slug: str
    team: str
    position: str
    aliases: tuple[str, ...] = ()


def strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", strip_accents(name).lower().replace("'", "")).strip("-")


def _lookup_player_id(name: str) -> int:
    from nba_api.stats.static import players as static_players  # offline table, no network

    target = strip_accents(name).lower()
    matches = [p for p in static_players.get_players() if strip_accents(p["full_name"]).lower() == target]
    if not matches:
        raise ValueError(f"No NBA player named {name!r}; add player_id to config/players.yaml")
    active = [p for p in matches if p["is_active"]] or matches
    return int(active[0]["id"])


def load_players(path: Path = PLAYERS_FILE) -> tuple[Player, ...]:
    entries = yaml.safe_load(path.read_text())["players"]
    roster = tuple(
        Player(
            player_id=int(e.get("player_id") or _lookup_player_id(e["name"])),
            name=e["name"],
            slug=e.get("slug") or slugify(e["name"]),
            team=e.get("team", ""),
            position=e.get("position", ""),
            aliases=tuple(e.get("aliases") or ()),
        )
        for e in entries
    )
    if len({p.player_id for p in roster}) != len(roster):
        raise ValueError(f"Duplicate players in {path}")
    return roster


@lru_cache(maxsize=1)
def get_players() -> tuple[Player, ...]:
    return load_players()


def by_id() -> dict[int, Player]:
    return {p.player_id: p for p in get_players()}


def by_slug() -> dict[str, Player]:
    return {p.slug: p for p in get_players()}
