"""The agent's scouting-report search: ``rag.store.retrieve`` plus a player filter.

Why filter by player? The eval showed the embedding confuses players: "How does
SGA generate steals?" can pull another guard's defense section. Once the router
knows the player, a Chroma ``where`` filter makes that mistake impossible.

With several players ("Compare Jokic and Embiid as passers") each gets its own
filtered search, so one player can't crowd the others out of the top k.
"""
from __future__ import annotations

import math

from nba_agent import config
from nba_agent.rag.store import Hit, retrieve


def search_reports(query: str, players: list[str] | None = None, k: int = config.TOP_K,
                   collection=None) -> list[Hit]:
    players = players or []
    if not players:
        return retrieve(query, k=k, collection=collection)
    per_player = max(2, math.ceil(k / len(players)))
    hits: list[Hit] = []
    for slug in players:
        hits.extend(retrieve(query, k=per_player, player_slug=slug, collection=collection))
    # Interleave by rank so the first few hits cover every player, then cap the total.
    by_player = [[h for h in hits if h.metadata["player_slug"] == s] for s in players]
    ordered = [h for rank in zip(*by_player) for h in rank]
    ordered += [h for group in by_player for h in group if h not in ordered]
    return ordered[:max(k, len(players) * 2)]
