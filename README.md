

# NBA Scouting & Stats Analysis Agent

An agent that answers basketball questions by combining **SQL over player game logs** with
**retrieval over scouting reports**, and cites where each claim came from.

It runs as a Dockerized FastAPI service: `POST /query` returns the answer, the route it took, the SQL
it ran and its citations as structured JSON.

## Demo

Also on its own page: [docs/DEMO.md](docs/DEMO.md).

Captured from the Docker container running locally (Claude mode), queried through the Swagger UI at
`http://localhost:8000/docs`.

**A live query, end to end.** "How many blocks did Wemby have in 2023-24?" The agent resolves the
nickname to `victor-wembanyama`, routes to `sql`, writes and runs the query, and answers with a
citation to the game logs (254 blocks, 3.6 per game, 71 games) in about 4 s.

![Live query in Swagger: Wembanyama blocks](docs/media/demo-wemby-blocks.gif)

**Scouting-report retrieval.** "How do defenses try to slow down Stephen Curry when he doesn't have
the ball?" has no number to look up, so the agent routes to `rag`: it pulls chunks from Curry's
defense and offense reports in ChromaDB and writes a game-plan answer where every claim carries a
report citation (`[R1]`, `[R2]`, `[R4]`, `[R5]`) pointing to the exact file and chunk id.

![Curry off-ball defense question routed to rag, with report citations](docs/media/demo-curry-off-ball-defense.gif)

**Judgement questions use both sources.** "Is fouling Giannis a good strategy given his free throw
shooting?" routes to `both`. The agent pulls his free-throw numbers from the game logs (65.7% on
10.7 attempts per game in 2023-24, `[S1]`, with the SQL shown) and weighs them against his scouting
reports (`[R1]`..`[R3]`). It then works out the trade-off itself (about 1.3 points per trip) and says
what the sources can't settle, rather than overclaiming.

![Fouling Giannis question routed to both, with SQL and report citations](docs/media/demo-giannis-fouling.gif)

**SQL + scouting reports in one answer.** "Why did Tatum's scoring drop in 2023-24?" routes to `both`:
the numbers come from the game logs `[S1]` and the context from season-review report chunks (`[R1]`, `[R4]`, `[R5]`),
each citation carrying its source file and chunk id. The agent also says what the sources *can't*
explain instead of guessing.

![Tatum question routed to both, with SQL and report citations](docs/media/query-both-tatum.png)

**Transparent SQL.** "What was LeBron's scoring average against the Suns in 2023-24?" routes to `sql`.
The exact query the model wrote is returned in the response, so every number can be checked
(24.4 ppg over 5 games vs PHX).

![LeBron vs Suns routed to sql, with the generated query](docs/media/query-sql-lebron-suns.png)

**It really runs in Docker.** `docker compose up --build` builds the image and the API starts with the index
and database loaded (`chunks=383 games=2586`). Each `POST /query` logs one structured line with the
route, players, per-node timings and citation count.

![Docker compose startup and structured query log](docs/media/docker-startup-logs.png)

## Architecture

```
                         POST /query {"question": ...}
                                     │
                          FastAPI (api/app.py)  ── timing middleware: X-Request-ID, X-Process-Time-Ms, logs
                                     │
                 ┌──────── LangGraph agent (agent/graph.py) ────────┐
                 │                                                  │
                 │   route ──► sql ──(error)──► repair_sql          │
                 │     │        │                                   │
                 │     │        ▼                                   │
                 │     └────► rag ──► synthesize                    │
                 └──────┬───────────┬────────────────┬─────────────┘
                        ▼           ▼                ▼
              SQLite game logs   ChromaDB        Claude (plan + answer,
              (read-only,        383 chunks,     structured outputs)
               2,586 games)      MiniLM ONNX     or offline fallback
                                     │
              AgentResponse JSON: answer, route, players, citations, sql, latency_ms, timings_ms
```

The router picks `sql` (numbers), `rag` (scouting prose) or `both`, and writes the SQL in the same
model call. On `both`, SQL runs first so it can find the player for questions that don't name one.

| component | status | numbers |
|---|---|---|
| Game logs in SQLite | done | 20 players, **2,586 games** (2022-23 and 2023-24 regular season) |
| Scouting reports | done | **60 reports** (3 per player) |
| ChromaDB index | done | **383 chunks** with citation metadata |
| Retrieval eval | done | 30 queries: **93% hit@5**, 93% hit@3, 77% hit@1 |
| LangGraph router agent | done | routes to SQL, RAG or both; safe SQL tool; cited answers; 50-question routing eval |
| FastAPI + Docker | done | `POST /query`, `/health`; Claude mode p50 **5.6 s**, p95 8.5 s; offline p95 251 ms (see Latency) |

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'

nba-ingest                    # game logs via nba_api (needs stats.nba.com)
nba-ingest --source mirror    # or: the same NBA.com box scores from a GitHub CSV mirror
python scripts/generate_season_reviews.py
nba-index                     # chunk + embed + store in data/chroma
nba-eval                      # retrieval metrics; --sweep to tune, --show-misses to debug
nba-ask "How does SGA generate steals?"   # ask the agent; prints the JSON response
nba-agent-eval --write        # routing + evidence eval over 50 questions
nba-serve                     # the HTTP API on :8000 (add --offline for no API calls)
nba-bench --write             # latency of the running API over the 50 questions
pytest
```

## Run the API

```bash
docker compose up --build                     # or, without Docker: nba-serve
curl -s localhost:8000/health
curl -s localhost:8000/query -H 'content-type: application/json' \
     -d '{"question": "Which rookie led the NBA in blocks?"}'
```

Open <http://localhost:8000/docs> for the interactive docs. Put `ANTHROPIC_API_KEY=...` in your shell or
in a `.env` file next to `docker-compose.yml` (both are git-ignored); with no key the service runs in
offline mode. The image bakes in the SQLite DB, the reports, the Chroma index and the embedding model,
so the container starts in about a second and downloads nothing.

Example response (trimmed):

```json
{
  "question": "Which rookie led the NBA in blocks and finished second for Defensive Player of the Year?",
  "answer": "From the game logs [S1]: ... Victor Wembanyama | 2023-24 | 71 | 3.6 ... [R1]",
  "route": "both",
  "players": ["victor-wembanyama"],
  "citations": [
    {"id": "S1", "kind": "sql", "label": "NBA.com game logs (SQLite)", "source": "data/nba.sqlite",
     "sql": "SELECT name, season, games, bpg FROM player_season_averages WHERE season = '2023-24' ORDER BY bpg DESC LIMIT 5"},
    {"id": "R1", "kind": "report", "label": "Victor Wembanyama - Defense and Intangibles Report - Defensive Role",
     "source": "data/reports/victor-wembanyama/defense.md", "chunk_id": "victor-wembanyama/defense#defensive-role-0"}
  ],
  "sql": ["SELECT name, season, games, bpg FROM player_season_averages ..."],
  "mode": "offline",
  "latency_ms": 282.8,
  "timings_ms": {"route": 12.3, "sql_1": 3.2, "rag": 259.6, "synthesize": 0.1},
  "warnings": []
}
```

Settings (env vars): `NBA_LLM` (auto/claude/offline), `NBA_LLM_MODEL` (default `claude-opus-5-5`),
`NBA_LLM_EFFORT` (low), `NBA_LLM_TIMEOUT` (20 s per model call), `LOG_LEVEL`.

`data/nba.sqlite` is committed, so you can skip `nba-ingest`. The Chroma index is not committed.
`nba-index` builds it, and `nba-ask`, `nba-agent-eval` and `nba-serve` build it automatically the first
time if it's missing (about 20 s). The index inside the Docker image is separate from the one on
your machine.

```python
from nba_agent.agent import Agent
res = Agent().ask("Which rookie led the NBA in blocks?")
print(res.route, res.players)        # both ['victor-wembanyama']
print(res.answer)
for c in res.citations:
    print(c.id, c.label, c.source)
```

**Claude vs offline mode.** With Anthropic credentials (`ant auth login`, or set `ANTHROPIC_API_KEY`)
the agent routes and answers with Claude (`claude-opus-5-5`). Without them it falls back to a keyword
router and template answers, so everything, including the tests, runs with no key. Force one with
`NBA_LLM=claude` or `NBA_LLM=offline`.

## Layout

```
config/players.yaml           the 20-player roster (edit to change players)
src/nba_agent/
  config.py                   paths and tunables (all overridable by env var)
  players.py                  roster loader, NBA.com ID lookup, slugs, aliases
  data/schema.sql             tables + player_season_averages view
  data/ingest.py              nba_api or mirror -> normalized rows -> SQLite
  rag/chunking.py             markdown -> section-aware chunks with metadata
  rag/store.py                ChromaDB build + retrieve() with citations
  rag/bm25.py                 optional keyword ranking for hybrid search
  eval/retrieval_eval.py      hit@k / MRR eval and parameter sweep
  eval/agent_eval.py          routing accuracy + evidence eval for the agent
  agent/graph.py              the LangGraph: route -> sql (-> repair) -> rag -> synthesize
  agent/llm.py                Claude calls (structured outputs) + offline fallback
  agent/sql_tool.py           read-only, authorizer-guarded SQL execution
  agent/retrieval_tool.py     player-filtered report search
  agent/offline.py            keyword router, SQL templates, template answers
  agent/entities.py           player / opponent name matching
  api/app.py                  FastAPI app: lifespan loading, /query, /health, timing middleware
  api/schemas.py              request / health / error bodies
  eval/latency_bench.py       p50/p95 latency of the running API
Dockerfile, docker-compose.yml
scripts/generate_season_reviews.py
data/nba.sqlite               game logs
data/reports/<player>/        offense.md, defense.md, season-review-2023-24.md
eval/queries.jsonl            30 labelled test queries
eval/results.md               tuning results and caveats
eval/agent_queries.jsonl      50 routing questions (40 dev, 10 held out)
eval/agent_results_*.md       agent eval output per mode
eval/latency_*.md             latency benchmark output per mode
docs/walkthrough.md           how and why each piece was built
```

## Data sources (read this)

- **Game logs:** NBA.com regular-season box scores. `nba-ingest` pulls them from stats.nba.com through
  [`nba_api`](https://github.com/swar/nba_api). `--source mirror` reads the same NBA.com data from the
  public [NocturneBear/NBA-Data-2010-2024](https://github.com/NocturneBear/NBA-Data-2010-2024) CSVs,
  which the committed DB was built from. The mirror ends at 2023-24.
- **Season reviews (20 reports):** generated entirely from the SQL data by
  `scripts/generate_season_reviews.py`. Every number is reproducible.
- **Offense and defense reports (40 reports):** **AI-drafted** (by Claude) as a synthesis of widely
  reported public information through mid-2024, with stat claims checked against `data/nba.sqlite`.
  They are not written by professional scouts and not quoted from any publication. Each file's front
  matter says so, and that label is carried into every chunk's `sources` metadata, so the agent's
  citations stay honest. Swapping in real, licensed scouting text only means dropping markdown files into
  `data/reports/<player>/` and re-running `nba-index`.

## Retrieval eval

Summary: dense MiniLM embeddings, 60-word section-aware chunks with 10-word overlap. Player nicknames
in each chunk's header fixed queries like "SGA". BM25 hybrid search was tested and made results worse
on this corpus. The queries were written by the report author, so treat the numbers as optimistic.
Full details are in [eval/results.md](eval/results.md).

## Agent eval

`nba-agent-eval` checks two things per question: did the router pick an acceptable route, and did
the source it used actually contain the answer (a relevant report section, or SQL rows with the
expected values). Offline mode results ([eval/agent_results_offline.md](eval/agent_results_offline.md)):

| split | questions | route accuracy | evidence found |
|---|---|---|---|
| dev | 40 | 100% | 100% |
| holdout | 10 | 60% | 60% |

On the 30 retrieval-eval questions, routing lifts evidence found from 93% (RAG only) to 100%: the two
misses (a question naming no player, and a cross-player games-played question) now go through SQL.
The keyword router was written while looking at the dev questions, so its dev score is overfit; the
held-out 60% is the honest number for it, and the reason Claude does the routing. Run
`nba-agent-eval --write` with credentials to produce `eval/agent_results_claude.md`.

## Latency

Target: under 4.0 s per response, measured end to end from the client. `nba-bench` sends the 50 eval
questions to the running API and reports p50, p95, max and the share under 4.0 s.

| mode | requests | p50 | p95 | max | under 4.0 s |
|---|---|---|---|---|---|
| Claude, `claude-opus-5-5` at effort low ([eval/latency_claude.md](eval/latency_claude.md)) | 100 | 5.6 s | 8.5 s | 15.2 s | 13% |
| offline ([eval/latency_offline.md](eval/latency_offline.md)) | 150 | 193 ms | 251 ms | 431 ms | 100% |

**Claude mode does not meet the 4.0 s target yet**: 13% of questions finish under 4.0 s. The
offline row is the floor (SQL, retrieval and HTTP without model calls), so nearly all of the time is
the two model calls. Mean time per node in Claude mode: `synthesize` 3.3 s, `route` 1.9 s, `rag` 0.7 s,
`sql` 6 ms, and `repair_sql` 4.0 s on the questions where the first SQL failed. Speeding it up was
left for later; the levers are listed in
[docs/walkthrough.md](docs/walkthrough.md#stage-10-latency-benchmark-evallatency_benchpy-nba-bench).

Re-measure with:

```bash
export ANTHROPIC_API_KEY=sk-ant-...
docker compose up -d --build
nba-bench --repeat 2 --write     # writes eval/latency_claude.md
```

## Where this breaks

Known limits, measured where possible. Each one is a deliberate scope cut, not a hidden bug.

**Data coverage**
- **The data stops at 2023-24.** The committed DB covers 20 players over two regular seasons
  (2022-23 and 2023-24), 2,586 game logs. Ask about 2024-25, the playoffs or any other player, and
  the agent has nothing to look up, so the best it can do is say it doesn't know.
- **There is no live stats API at query time.** The agent reads only `data/nba.sqlite`. `nba-ingest`
  can refresh it from stats.nba.com, but that's a manual step, and if stats.nba.com is down or blocks
  the request there is no automatic fallback to the mirror. A stale DB is served as if it were current.

**Scouting reports**
- **40 of the 60 reports are AI-drafted**, not written by scouts. Their stat claims were checked
  against the DB, and every citation carries the AI-drafted label, but the judgments in them (a
  player's tendencies, how defenses guard him) are only as good as that draft.

**Retrieval**
- **93% hit@5, but 77% hit@1.** The right section is usually in the top five, often not first. When
  the synthesizer leans on the top chunk, roughly one answer in four starts from a less relevant one.
- **The 30 eval questions were written by the same author as the reports**, so they share wording.
  Real users phrasing things differently will score lower than this.

**Routing**
- **The offline keyword router gets 60% on the 10 held-out questions** (100% on dev, which it was
  tuned on). If the Claude call fails (no key, network, rate limit), the agent silently drops to this
  router, so quality falls off a cliff while the response still looks normal. The only signal is the
  `warnings` field in the JSON.
- **Claude routing is 92% on dev and 100% on holdout, but the holdout is only 10 questions.** That
  is too small to call it solved. Of the three dev misses, two add a SQL step to a reports-only
  question (extra latency), and one picks `sql` for a `both` question, so the answer has the numbers
  but not the scouting context.

**SQL**
- **One repair attempt, then it gives up.** If the model's SQL errors, `repair_sql` gets one try. If
  that fails too, the answer is written without SQL rows (or from reports only, on `both` questions).
- **An empty result is not treated as an error.** A query that runs but returns zero rows, for
  example from a misspelled team abbreviation or the wrong season string, goes straight to synthesis
  with no repair. Results are also capped at 200 rows and 2 s per query.

**Latency**
- **Claude mode p95 is 8.5 s** (p50 5.6 s, 13% under the 4.0 s target). Nearly all of that is the two
  model calls; a failed SQL query adds another 4 s for the repair. There is no response caching, so a
  repeated question pays the full cost every time.
