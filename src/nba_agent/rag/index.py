"""Chunk the scouting reports and (re)build the ChromaDB collection.

    nba-index                     # defaults from config.py
    nba-index --max-words 150 --overlap 30
"""
from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path

from nba_agent import config
from nba_agent.rag.chunking import chunk_corpus
from nba_agent.rag.store import build_collection, get_client


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--reports", type=Path, default=config.REPORTS_DIR)
    ap.add_argument("--chroma", type=Path, default=config.CHROMA_DIR)
    ap.add_argument("--max-words", type=int, default=config.CHUNK_MAX_WORDS)
    ap.add_argument("--overlap", type=int, default=config.CHUNK_OVERLAP_WORDS)
    args = ap.parse_args(argv)

    chunks = chunk_corpus(args.reports, args.max_words, args.overlap)
    build_collection(chunks, get_client(args.chroma))
    reports = {(c.metadata["player_slug"], c.metadata["report_id"]) for c in chunks}
    players = Counter(c.metadata["player_slug"] for c in chunks)
    print(f"indexed {len(chunks)} chunks from {len(reports)} reports ({len(players)} players) into {args.chroma}")


if __name__ == "__main__":
    main()
