# Latency benchmark (offline mode)

Run: `nba-bench --url ... --repeat 3 --concurrency 1`, 150 requests, 0 errors. Target: p95 under 4.0 s (client-measured, end to end).

| metric | value |
|---|---|
| p50_ms | 192.9 |
| p95_ms | 251.3 |
| max_ms | 430.7 |
| mean_ms | 153.0 |
| agent_p50_ms | 189.8 |
| under 4.0 s | 100% |
| responses with warnings (fallbacks) | 0 |

## By route

| route | n | p50 ms | p95 ms |
|---|---|---|---|
| both | 30 | 200.6 | 237.5 |
| rag | 75 | 201.2 | 392.6 |
| sql | 45 | 7.5 | 9.6 |

## Mean time per graph node

| node | mean ms |
|---|---|
| route | 0.4 |
| rag | 208.6 |
| synthesize | 0.1 |
| sql | 2.0 |
