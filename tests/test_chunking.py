from pathlib import Path

from nba_agent.rag.chunking import chunk_report, load_report, window

REPORT = """---
player: Test Player
report_id: offense
title: Offensive Profile
date: 2024-06-01
sources: ["NBA.com box scores 2023-24"]
---
# Test Player: Offensive Profile

## Scoring
One two three. Four five six.

## Passing
Seven eight nine.
"""


def test_chunk_report(tmp_path: Path):
    p = tmp_path / "test-player" / "offense.md"
    p.parent.mkdir()
    p.write_text(REPORT)
    chunks = chunk_report(load_report(p), max_words=50, overlap_words=0)
    assert [c.chunk_id for c in chunks] == ["test-player/offense#scoring-0", "test-player/offense#passing-0"]
    assert chunks[0].text.startswith("Test Player | Offensive Profile | Scoring\n")
    assert chunks[0].metadata["sources"] == "NBA.com box scores 2023-24"


def test_window_splits_and_overlaps():
    text = " ".join(f"w{i}." for i in range(30))
    parts = window(text, max_words=10, overlap_words=2)
    assert len(parts) > 2
    assert parts[1].split()[:2] == parts[0].split()[-2:]


def test_bm25_and_rrf():
    from nba_agent.rag.bm25 import BM25, reciprocal_rank_fusion

    idx = BM25(["a", "b"], ["SGA steals passing lanes", "Jokic passing hub"])
    assert idx.search("SGA steals", k=2)[0][0] == "a"
    assert reciprocal_rank_fusion([["x", "y"], ["y", "z"]])[0] == "y"
