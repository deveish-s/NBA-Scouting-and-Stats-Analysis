# Latency benchmark (claude mode)

Run: `http://127.0.0.1:8000, concurrency 1`, 100 requests, 0 errors. Target: p95 under 4.0 s (client-measured, end to end).

Measured by Dev on their own machine (Windows) on 2026-12-13 with `nba-bench --repeat 2 --write`,
model `claude-opus-5-5` at effort `low`. Copied here from that run's output.

| metric | value |
|---|---|
| p50_ms | 5592.3 |
| p95_ms | 8505.0 |
| max_ms | 15151.1 |
| mean_ms | 5811.5 |
| agent_p50_ms | 5554.7 |
| under 4.0 s | 13% |
| responses with warnings (fallbacks) | 0 |

## By route

| route | n | p50 ms | p95 ms |
|---|---|---|---|
| both | 24 | 6621.9 | 11273.5 |
| rag | 34 | 5530.6 | 6380.6 |
| sql | 42 | 4991.1 | 8404.5 |

## Mean time per graph node

| node | mean ms |
|---|---|
| route | 1902.9 |
| rag | 722.4 |
| synthesize | 3336.5 |
| sql | 5.9 |
| repair_sql | 4031.6 |
