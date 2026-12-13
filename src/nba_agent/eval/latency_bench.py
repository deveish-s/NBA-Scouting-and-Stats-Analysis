"""Latency benchmark for the HTTP service: is a question answered in under 4.0 s?

Sends the 50 questions in eval/agent_queries.jsonl to ``POST /query`` and reports
p50 / p95 / max latency, the share under the target, a breakdown by route, and the
mean time spent in each graph node (from the response's ``timings_ms``).

    nba-serve &                               # start the API first (or docker compose up)
    nba-bench                                 # against http://127.0.0.1:8000
    nba-bench --url http://localhost:8000 --repeat 3 --write
    nba-bench --in-process --offline          # no server: call Agent.ask() directly

Two latency numbers are recorded per question:

- ``client``: wall-clock time the benchmark waited for the HTTP response. This is
  what a user feels, so the 4.0 s target is checked against it.
- ``agent``: the ``latency_ms`` field the agent reports (the graph only).

The gap between them is HTTP + JSON overhead, normally a few milliseconds.
Only stdlib HTTP is used, so the benchmark has no extra dependencies.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import time
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from nba_agent import config

TARGET_MS = 4000.0
QUERIES = config.EVAL_DIR / "agent_queries.jsonl"


def _pct(xs: list[float], p: float) -> float:
    """Nearest-rank percentile (no interpolation): p95 of 50 samples is the 48th smallest (ceil(0.95 * 50))."""
    s = sorted(xs)
    return s[max(0, min(len(s) - 1, math.ceil(p / 100 * len(s)) - 1))]


def _http_ask(url: str, timeout: float):
    def ask(question: str) -> dict:
        req = urllib.request.Request(f"{url.rstrip('/')}/query", data=json.dumps({"question": question}).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    return ask


def _local_ask():
    from nba_agent.agent.graph import Agent
    agent = Agent()
    return lambda q: agent.ask(q).model_dump()


def run(ask, questions: list[str], concurrency: int = 1) -> list[dict]:
    def one(q: str) -> dict:
        t = time.perf_counter()
        try:
            body, err = ask(q), None
        except Exception as e:  # count failures instead of aborting the whole run
            body, err = None, f"{type(e).__name__}: {e}"
        row = {"question": q, "client_ms": round((time.perf_counter() - t) * 1000, 1), "error": err}
        if body:
            row.update(agent_ms=body["latency_ms"], route=body["route"], mode=body["mode"],
                       timings_ms=body.get("timings_ms", {}), warnings=len(body.get("warnings", [])))
        return row

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        return list(pool.map(one, questions))


def summarize(rows: list[dict], target_ms: float = TARGET_MS) -> dict:
    ok = [r for r in rows if not r["error"]]
    lat = [r["client_ms"] for r in ok]
    by_route, nodes = defaultdict(list), defaultdict(list)
    for r in ok:
        by_route[r["route"]].append(r["client_ms"])
        for name, ms in r["timings_ms"].items():
            nodes[name.split("_")[0] if name.startswith("sql_") else name].append(ms)
    return {
        "requests": len(rows), "errors": len(rows) - len(ok),
        "modes": sorted({r["mode"] for r in ok}),
        "p50_ms": _pct(lat, 50) if lat else None, "p95_ms": _pct(lat, 95) if lat else None,
        "max_ms": max(lat) if lat else None, "mean_ms": round(statistics.mean(lat), 1) if lat else None,
        "under_target": round(sum(x < target_ms for x in lat) / len(rows), 3) if rows else 0,
        "agent_p50_ms": _pct([r["agent_ms"] for r in ok], 50) if ok else None,
        "with_warnings": sum(1 for r in ok if r["warnings"]),
        "by_route": {k: {"n": len(v), "p50_ms": _pct(v, 50), "p95_ms": _pct(v, 95)} for k, v in sorted(by_route.items())},
        "node_mean_ms": {k: round(statistics.mean(v), 1) for k, v in nodes.items()},
        "target_ms": target_ms,
    }


def to_markdown(s: dict, where: str) -> str:
    lines = [f"# Latency benchmark ({', '.join(s['modes']) or 'no successful requests'} mode)", "",
             f"Run: `{where}`, {s['requests']} requests, {s['errors']} errors. Target: p95 under "
             f"{s['target_ms'] / 1000:.1f} s (client-measured, end to end).", "",
             "| metric | value |", "|---|---|"]
    for k in ("p50_ms", "p95_ms", "max_ms", "mean_ms", "agent_p50_ms"):
        lines.append(f"| {k} | {s[k]} |")
    lines += [f"| under {s['target_ms'] / 1000:.1f} s | {s['under_target']:.0%} |",
              f"| responses with warnings (fallbacks) | {s['with_warnings']} |", "",
              "## By route", "", "| route | n | p50 ms | p95 ms |", "|---|---|---|---|"]
    lines += [f"| {k} | {v['n']} | {v['p50_ms']} | {v['p95_ms']} |" for k, v in s["by_route"].items()]
    lines += ["", "## Mean time per graph node", "", "| node | mean ms |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in s["node_mean_ms"].items()]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default=os.getenv("NBA_API_URL", "http://127.0.0.1:8000"))
    ap.add_argument("--in-process", action="store_true", help="call Agent.ask() directly instead of HTTP")
    ap.add_argument("--offline", action="store_true", help="with --in-process: force the offline brain")
    ap.add_argument("--repeat", type=int, default=1, help="send every question this many times")
    ap.add_argument("--concurrency", type=int, default=1, help="parallel requests (1 = one user)")
    ap.add_argument("--warmup", type=int, default=2, help="untimed requests first")
    ap.add_argument("--timeout", type=float, default=60.0)
    ap.add_argument("--write", action="store_true", help="write eval/latency_<mode>.md and .json")
    args = ap.parse_args(argv)
    if args.offline:
        os.environ["NBA_LLM"] = "offline"

    questions = [json.loads(l)["query"] for l in QUERIES.read_text().splitlines() if l.strip()]
    ask = _local_ask() if args.in_process else _http_ask(args.url, args.timeout)
    for q in questions[:args.warmup]:
        ask(q)
    rows = run(ask, questions * args.repeat, args.concurrency)
    s = summarize(rows)
    where = "in-process" if args.in_process else args.url
    print(to_markdown(s, f"{where}, concurrency {args.concurrency}"))
    if args.write:
        mode = "-".join(s["modes"]) or "failed"
        (config.EVAL_DIR / f"latency_{mode}.md").write_text(to_markdown(s, f"nba-bench --url ... --repeat {args.repeat} "
                                                                            f"--concurrency {args.concurrency}"))
        (config.EVAL_DIR / f"latency_{mode}.json").write_text(json.dumps({"summary": s, "rows": rows}, indent=1))
        print(f"wrote eval/latency_{mode}.md")


if __name__ == "__main__":
    main()
