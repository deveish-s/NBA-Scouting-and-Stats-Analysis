"""Retrieval eval: hit rate@k and MRR over labelled test queries.

eval/queries.jsonl holds one query per line:

    {"id": "q01", "query": "...", "relevant": ["nikola-jokic/offense#passing"]}

Labels are *sections* ("<player>/<report>#<section-slug>"), not chunk ids, so
they stay valid when chunk size changes. A retrieved chunk counts as a hit if it
belongs to any relevant section.

    nba-eval                              # evaluate current config
    nba-eval --sweep                      # grid over chunk size / overlap
"""
from __future__ import annotations

import argparse
import itertools
import json
from dataclasses import dataclass
from pathlib import Path

import chromadb

from nba_agent import config
from nba_agent.rag.chunking import chunk_corpus
from nba_agent.rag.store import build_collection, retrieve

QUERIES = config.EVAL_DIR / "queries.jsonl"


def load_queries(path: Path = QUERIES) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def section_of(chunk_id: str) -> str:
    return chunk_id.rsplit("-", 1)[0]


@dataclass
class Result:
    mode: str
    max_words: int
    overlap: int
    n_chunks: int
    hit_at: dict[int, float]
    mrr: float
    misses: list[dict]


def evaluate(queries: list[dict], max_words: int, overlap: int, ks=(1, 3, 5), reports=config.REPORTS_DIR,
             mode: str = config.RETRIEVAL_MODE) -> Result:
    chunks = chunk_corpus(reports, max_words, overlap)
    col = build_collection(chunks, chromadb.EphemeralClient(), name=f"eval_{max_words}_{overlap}")
    hits = {k: 0 for k in ks}
    rr_total, misses = 0.0, []
    for q in queries:
        relevant = set(q["relevant"])
        ranked = [section_of(h.chunk_id) for h in retrieve(q["query"], k=max(ks), collection=col, mode=mode)]
        rank = next((i + 1 for i, s in enumerate(ranked) if s in relevant), None)
        for k in ks:
            hits[k] += int(rank is not None and rank <= k)
        rr_total += 1 / rank if rank else 0.0
        if rank is None or rank > min(ks):
            misses.append({"id": q["id"], "query": q["query"], "rank": rank, "top": ranked[:3]})
    n = len(queries)
    return Result(mode, max_words, overlap, len(chunks), {k: hits[k] / n for k in ks}, rr_total / n, misses)


def fmt(r: Result) -> str:
    hit = " ".join(f"hit@{k}={v:.0%}" for k, v in r.hit_at.items())
    return f"mode={r.mode:<6} max_words={r.max_words:<4} overlap={r.overlap:<3} chunks={r.n_chunks:<4} {hit} MRR={r.mrr:.3f}"


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--queries", type=Path, default=QUERIES)
    ap.add_argument("--sweep", action="store_true")
    ap.add_argument("--max-words", type=int, default=config.CHUNK_MAX_WORDS)
    ap.add_argument("--overlap", type=int, default=config.CHUNK_OVERLAP_WORDS)
    ap.add_argument("--mode", choices=("dense", "hybrid"), default=config.RETRIEVAL_MODE)
    ap.add_argument("--show-misses", action="store_true")
    ap.add_argument("--json", type=Path, help="write results to this file")
    args = ap.parse_args(argv)

    queries = load_queries(args.queries)
    print(f"{len(queries)} queries")
    grid = (itertools.product(("dense", "hybrid"), (40, 60, 90, 150), (0, 10)) if args.sweep
            else [(args.mode, args.max_words, args.overlap)])
    results = []
    for mode, max_words, overlap in grid:
        r = evaluate(queries, max_words, overlap, mode=mode)
        results.append(r)
        print(fmt(r))
        if args.show_misses:
            for m in r.misses:
                print(f"   miss {m['id']} rank={m['rank']} {m['query']!r} -> {m['top']}")
    if args.json:
        args.json.write_text(json.dumps([r.__dict__ for r in results], indent=2))


if __name__ == "__main__":
    main()
