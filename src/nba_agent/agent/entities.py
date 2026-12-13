"""Find which of the 20 players a question is about, without a model call.

The router uses this two ways: as a hint in the Claude prompt, and as the whole
player detection in offline mode. Matching rules:

- Full names match case-insensitively, with accents stripped ("Doncic" = "Dončić").
- Last names and aliases match case-sensitively on word boundaries, so "Green"
  matches Draymond but "a green light" doesn't, and "Ant" doesn't match "anti".
- A last name is skipped if two roster players share it, or if it is another
  player's first name: "James" could mean LeBron James or James Harden. First
  names are never used on their own ("Tyrese" is both Haliburton and Maxey).
"""
from __future__ import annotations

import re
from collections import Counter
from functools import lru_cache

from nba_agent.players import Player, get_players, strip_accents

_TEAM_NAMES = {
    "hawks": "ATL", "celtics": "BOS", "nets": "BKN", "hornets": "CHA", "bulls": "CHI", "cavaliers": "CLE",
    "cavs": "CLE", "mavericks": "DAL", "mavs": "DAL", "nuggets": "DEN", "pistons": "DET", "warriors": "GSW",
    "rockets": "HOU", "pacers": "IND", "clippers": "LAC", "lakers": "LAL", "grizzlies": "MEM", "heat": "MIA",
    "bucks": "MIL", "timberwolves": "MIN", "wolves": "MIN", "pelicans": "NOP", "knicks": "NYK",
    "thunder": "OKC", "magic": "ORL", "76ers": "PHI", "sixers": "PHI", "suns": "PHX", "blazers": "POR",
    "trail blazers": "POR", "kings": "SAC", "spurs": "SAS", "raptors": "TOR", "jazz": "UTA", "wizards": "WAS",
}
TRICODES = set(_TEAM_NAMES.values())


@lru_cache(maxsize=1)
def _patterns() -> list[tuple[re.Pattern, str]]:
    roster = get_players()
    last_counts = Counter(p.name.split()[-1] for p in roster)
    first_names = {p.name.split()[0] for p in roster}
    pats: list[tuple[re.Pattern, str]] = []
    for p in roster:
        pats.append((re.compile(rf"\b{re.escape(strip_accents(p.name))}\b", re.I), p.slug))
        last = p.name.split()[-1]
        if last_counts[last] == 1 and last not in first_names:
            pats.append((re.compile(rf"\b{re.escape(last)}\b"), p.slug))
        for alias in p.aliases:
            pats.append((re.compile(rf"(?<![\w-]){re.escape(alias)}(?![\w-])"), p.slug))
    return pats


def find_players(text: str) -> list[str]:
    """Slugs of roster players named in ``text``, in order of first mention."""
    text = strip_accents(text)
    found: dict[str, int] = {}
    for pat, slug in _patterns():
        m = pat.search(text)
        if m and (slug not in found or m.start() < found[slug]):
            found[slug] = m.start()
    return sorted(found, key=found.get)


def find_opponent(text: str) -> str | None:
    """Team after "vs"/"against": a tricode ("vs BOS") or a nickname ("against the Celtics").
    Nicknames only count after those words, so "heat check" or "Detroit's record" don't."""
    m = re.search(r"\b(?:vs\.?|versus|against)\s+(?:the\s+)?([A-Z]{3})\b", text)
    if m and m.group(1) in TRICODES:
        return m.group(1)
    lowered = text.lower()
    for name, code in _TEAM_NAMES.items():
        if re.search(rf"\b(?:vs\.?|versus|against)\s+(?:the\s+)?{re.escape(name)}\b", lowered):
            return code
    return None


def player_by_slug(slug: str) -> Player | None:
    return next((p for p in get_players() if p.slug == slug), None)
