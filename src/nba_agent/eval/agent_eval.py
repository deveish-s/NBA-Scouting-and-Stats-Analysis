"""Agent eval: does the router pick the right source, and does that source hold the answer?

eval/agent_queries.jsonl has 50 questions in two splits:

- dev (40): the 30 retrieval-eval queries plus 10 stat questions. The offline
  keyword router was written while looking at these, so its dev score is optimistic.
- holdout (10): written after the router was frozen and never used to tune it.
  Report this number when you want an honest one.

Each lists the acceptable routes and how to check the evidence:

    {"id": "q11", "query": "...", "routes": ["both"],
     "relevant": ["victor-wembanyama/defense#defensive-role"],   # report sections (hit@k)
     "sql_contains": ["Victor Wembanyama"]}                       # strings the SQL rows must contain

A question passes *evidence* if any source it used found the answer: a retrieved
chunk from a relevant section, or SQL rows containing every expected string.
The RAG-only baseline runs plain ``retrieve()`` on the same questions, so the two
numbers show what routing adds.

    nba-agent-eval                 # Claude if credentials are set, else offline
    nba-agent-eval --offline       # keyword router (free, deterministic)
    nba-agent-eval --write         # also write eval/agent_results_<mode>.md
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import time
from pathlib import Path

from nba_agent import config
from nba_agent.eval.retrieval_eval import section_of

QUERIES = config.EVAL_DIR / "agent_queries.jsonl"


def load(path: Path = QUERIES) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _sql_ok(state: dict, expected: list[str]) -> bool:
    res = state.get("sql_result")
    if not expected or res is None or not res.ok:
        return False
    text = " ".join(str(v) for row in res.rows for v in row) + " " + " ".join(res.columns)
    return all(e in text for e in expected)


def _rag_ok(state: dict, relevant: list[str]) -> bool:
    return bool(relevant) and any(section_of(h.chunk_id) in set(relevant) for h in state.get("hits") or [])


def run(queries: list[dict], brain=None) -> dict:
    from nba_agent.agent.graph import build_graph
    from nba_agent.rag.store import retrieve
    graph = build_graph(brain)
    rows = []
    for q in queries:
        t = time.perf_counter()
        state = graph.invoke({"question": q["query"]})
        ms = (time.perf_counter() - t) * 1000
        route = state["plan"].route
        rag_ok, sql_ok = _rag_ok(state, q.get("relevant", [])), _sql_ok(state, q.get("sql_contains", []))
        baseline = (_rag_ok({"hits": retrieve(q["query"], k=config.TOP_K)}, q["relevant"])
                    if q.get("relevant") else None)
        rows.append({"id": q["id"], "split": q.get("split", "dev"), "query": q["query"], "route": route, "route_ok": route in q["routes"],
                     "expected": "/".join(q["routes"]), "evidence_ok": rag_ok or sql_ok, "rag_ok": rag_ok,
                     "sql_ok": sql_ok, "baseline_ok": baseline, "ms": ms, "mode": state["mode"],
                     "sql_error": getattr(state.get("sql_result"), "error", None)})
    def rate(rs, key):
        return sum(bool(r[key]) for r in rs) / len(rs) if rs else 0.0

    splits = {s: [r for r in rows if r["split"] == s] for s in ("dev", "holdout")}
    retrieval_set = [r for r in splits["dev"] if r["id"].startswith("q")]  # the original 30
    return {
        "mode": rows[0]["mode"] if rows else "",
        "splits": {s: {"n": len(rs), "route_acc": rate(rs, "route_ok"), "evidence_acc": rate(rs, "evidence_ok")}
                   for s, rs in splits.items()},
        "rag_subset_n": len(retrieval_set),
        "agent_on_rag_subset": rate(retrieval_set, "evidence_ok"),
        "baseline_on_rag_subset": rate(retrieval_set, "baseline_ok"),
        "median_ms": statistics.median(r["ms"] for r in rows),
        "rows": rows,
    }


def to_markdown(res: dict) -> str:
    lines = [
        "# Agent eval results", "",
        f"Mode: **{res['mode']}**. Reproduce with `nba-agent-eval{' --offline' if res['mode'] == 'offline' else ''}`.", "",
        "| split | questions | route accuracy | evidence found |", "|---|---|---|---|",
        *[f"| {s} | {v['n']} | **{v['route_acc']:.0%}** | **{v['evidence_acc']:.0%}** |"
          for s, v in res["splits"].items()], "",
        "| retrieval-eval questions | value |", "|---|---|",
        f"| evidence found, the {res['rag_subset_n']} retrieval-eval questions: agent | **{res['agent_on_rag_subset']:.0%}** |",
        f"| same {res['rag_subset_n']} questions: RAG-only baseline (hit@{config.TOP_K}) | {res['baseline_on_rag_subset']:.0%} |",
        f"| median agent latency | {res['median_ms']:.0f} ms |", "",
        "| id | split | expected | got | route | evidence | baseline | question |", "|---|---|---|---|---|---|---|---|",
    ]
    mark = {True: "yes", False: "**no**", None: "-"}
    for r in res["rows"]:
        lines.append(f"| {r['id']} | {r['split']} | {r['expected']} | {r['route']} | {mark[r['route_ok']]} | "
                     f"{mark[r['evidence_ok']]} | {mark[r['baseline_ok']]} | {r['query']} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--queries", type=Path, default=QUERIES)
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--write", action="store_true", help="write eval/agent_results_<mode>.md")
    args = ap.parse_args(argv)
    if args.offline:
        os.environ["NBA_LLM"] = "offline"
    res = run(load(args.queries))
    md = to_markdown(res)
    print(md)
    if args.write:
        (config.EVAL_DIR / f"agent_results_{res['mode']}.md").write_text(md)


if __name__ == "__main__":
    main()
