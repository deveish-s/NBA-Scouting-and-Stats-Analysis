# Build walkthrough

This walks through how the project is built, in the order it was built, and why each piece looks the
way it does. Read it with the code open next to it.

```
config/players.yaml ──► players.py ──► ingest.py ──► data/nba.sqlite ──► agent/sql_tool.py ─┐
                                            │
                                            ▼
                   scripts/generate_season_reviews.py ──► data/reports/<player>/*.md
                                                               │
                                       rag/chunking.py ◄───────┘
                                            │
                                       rag/store.py ──► ChromaDB (data/chroma)
                                            │
                                  eval/retrieval_eval.py ──► eval/results.md
                                            │
                                  agent/retrieval_tool.py ──► agent/graph.py ◄──────────┘
                                                                   │
                                                  eval/agent_eval.py, nba-ask
                                                                   │
                              api/app.py (FastAPI) ◄───────────────┘
                                   │
                    Dockerfile + docker-compose.yml ──► container on :8000
                                   │
                         eval/latency_bench.py ──► eval/latency_<mode>.md
```

## Stage 0: Project layout

- `src/nba_agent/` is an installable package (`pip install -e .`). Using the `src/` layout means tests
  import the installed package, not whatever happens to be in the current folder.
- `config.py` holds every path and tunable. Each one can be overridden with an environment variable
  (`NBA_DB_PATH`, `NBA_CHUNK_MAX_WORDS`, and so on). Docker and FastAPI will need this later.
- `pyproject.toml` registers the commands: `nba-ingest`, `nba-index`, `nba-eval`, `nba-ask`, `nba-agent-eval`, and (step 5) `nba-serve` and `nba-bench`.

## Stage 1: Roster

`config/players.yaml` lists the 20 players. Only `name` is required. `players.py`:

1. Looks up each player's NBA.com `personId` in `nba_api.stats.static.players`. That's a table bundled
   with the library, so the lookup needs no network.
2. Builds a slug (`De'Aaron Fox` becomes `deaaron-fox`). The slug names the report folder and goes into
   every chunk's metadata.
3. Reads `aliases` (SGA, KD, Wemby), which get injected into chunk text. See Stage 5 for why.

**Design point:** the `player_id` and the slug are the two join keys that link SQL rows, report files
and vector-store chunks. When the agent answers "How efficient was SGA, and how do teams guard him?",
it uses the ID for the SQL half and the slug to filter the RAG half.

## Stage 2: SQL schema (`data/schema.sql`)

- `players`: one row per player.
- `player_game_logs`: one row per player per game, with primary key `(player_id, game_id)`. Raw counting
  stats only (fgm, fga, fg3m, ...).
- `player_season_averages` is a **view**, not a table. It computes per-game averages and *weighted*
  percentages: `SUM(fgm) / SUM(fga)`, not `AVG(fg_pct)`. A 1-for-1 night and a 10-for-20 night shouldn't
  count equally. It also computes true shooting, `PTS / (2 * (FGA + 0.44 * FTA))`.
- Indexes on `(player_id, season)`, `game_date` and `opponent` match the questions the agent will ask:
  "X's last 10 games", "X against BOS".

Why SQLite? It's a single file, needs no server, and ships inside the Docker image. The SQL is
standard, so moving to Postgres later only means changing the connection.

## Stage 3: Ingestion (`data/ingest.py`)

There are two sources, normalized into the same row dict by `_row()`:

| source | when | how |
|---|---|---|
| `nba_api` | your machine | `PlayerGameLog(player_id, season)`, then sleeps 0.8 s between calls (stats.nba.com throttles) |
| `mirror` | CI or a sandbox without stats.nba.com | CSV export of the same NBA.com box scores on GitHub (NocturneBear/NBA-Data-2010-2024), joined to team totals for W/L |

Normalization details worth knowing:

- Minutes come as `"34:12"` and are stored as 34.2.
- `"BOS @ NYK"` is parsed into team BOS, opponent NYK, `is_home=0`; `"vs."` means home.
- Game IDs are zero-padded to 10 characters, because the mirror drops the leading `00`.
- DNP rows (blank or zero minutes) are skipped.
- The table is fully rebuilt on each run, so changing the roster never leaves stale rows behind.

Result: **2,586 games** for 20 players across 2022-23 and 2023-24. To sanity-check, compare against
numbers you know, for example `SELECT * FROM player_season_averages WHERE name='Nikola Jokic'` should give
26.4 / 12.4 / 9.0 for 2023-24.

## Stage 4: Scouting reports (`data/reports/`)

Each player has 3 markdown files with YAML front matter (`player`, `report_id`, `title`, `date`,
`author`, `sources`):

| file | how it was made | sections |
|---|---|---|
| `season-review-2023-24.md` | **generated from SQL** by `scripts/generate_season_reviews.py` | stat line, year-over-year, scoring distribution, W/L and home/away splits, top games |
| `offense.md` | AI-drafted prose, numbers checked against the DB | role, scoring, shooting, playmaking, limitations, lineup fit |
| `defense.md` | AI-drafted prose | defensive role, rebounding, durability, game-plan notes, outlook |

The `sources` field is part of the data model: it travels into chunk metadata, so every answer can say
where its claim came from, including "AI-drafted" when that's the truth.

## Stage 5: Chunking (`rag/chunking.py`)

1. Split the front matter from the body.
2. Split the body at `##` headings. **Sections are the unit of meaning**: "Shooting" and "Playmaking"
   answer different questions, so a chunk should never straddle the two.
3. If a section is longer than `max_words`, split it at paragraph and then sentence boundaries, carrying
   `overlap` words into the next chunk.
4. Prefix each chunk with a header: `Shai Gilgeous-Alexander (SGA, Shai) | Defense and Intangibles Report | Defensive Role`.
   Without it, a chunk that says "He averaged 2.0 steals" doesn't say *who*. The embedding needs the
   name, and the aliases cover queries that use nicknames.
5. Chunk ID: `shai-gilgeous-alexander/defense#defensive-role-0`. It's stable and human-readable, and it
   doubles as the citation key.

Metadata stored per chunk: player, player_slug, report_id, report_title, section, section_index,
chunk_index, source_path, sources, date.

## Stage 6: Embedding and indexing (`rag/store.py`, `rag/index.py`)

- The embedding model is **all-MiniLM-L6-v2** through Chroma's built-in ONNX runtime. It produces
  384-dimension vectors, runs on CPU, needs no API key, and embeds 383 chunks in a few seconds.
- `build_collection` drops and rebuilds the collection, so the index always matches the reports on disk.
  It uses cosine distance (`hnsw:space: cosine`).
- `retrieve(query, k, player_slug=None)` returns `Hit` objects with a `.citation` such as
  `[Bam Adebayo - Offensive Scouting Report - Shooting](data/reports/bam-adebayo/offense.md)`.
  `player_slug` becomes a Chroma `where` filter. The agent's router will set it once it knows which
  player a question is about.
- `mode="hybrid"` adds a BM25 keyword ranking (`rag/bm25.py`, about 60 lines) fused with reciprocal rank
  fusion. It's included because the eval showed it *didn't* help on this corpus, which is worth knowing.

## Stage 7: Retrieval eval (`eval/`)

- `queries.jsonl` has 30 questions. Each is labelled with the **section(s)** that answer it, for example
  `"relevant": ["bam-adebayo/offense#shooting"]`. Labelling sections rather than chunk IDs means the
  labels survive when chunk size changes, which is the thing being tuned.
- Metrics:
  - **hit@k**: the fraction of queries with at least one relevant chunk in the top k.
  - **MRR**: mean of 1/rank of the first relevant hit.
- `nba-eval --sweep` rebuilds an in-memory index for each config, so experiments never touch the real
  index.
- Outcome: dense, 60 words, 10-word overlap gives **93% hit@5 and 77% hit@1**. The full tuning story
  and the caveats are in `eval/results.md`.

## Stage 8: The LangGraph agent (`src/nba_agent/agent/`)

### What LangGraph is, in one paragraph

LangGraph runs a **state machine**. You define a state (a typed dict), some **nodes** (plain Python
functions that take the state and return a partial update), and **edges** between them. A
**conditional edge** is a function that looks at the state and returns the name of the next node.
LangGraph merges each node's update into the state and follows the edges until it reaches `END`.
That's all this agent uses. There is no "LLM decides which tool to call in a loop" here: the model
makes one routing decision, and the graph's edges carry it out. That keeps the agent predictable,
testable and fast.

### The graph (`agent/graph.py`)

```
                       ┌─────────── route = rag ──────────┐
                       │                                  ▼
    START ─► route ────┤                                 rag ─► synthesize ─► END
                       │                                  ▲          ▲
                       └─ route = sql/both ─► sql ─ both ─┘          │
                                              │ ▲  └──── sql only ───┘
                                     error,   ▼ │
                                   1st try   repair_sql
```

| node | does | model call? |
|---|---|---|
| `route` | asks the brain for a `Plan`: route, players, SQL, search query | yes (1) |
| `sql` | runs the planned query through the safe SQL tool | no |
| `repair_sql` | on a SQL error, asks the brain to fix the query, once | only on error |
| `rag` | player-filtered search over the Chroma index | no |
| `synthesize` | writes the answer from numbered sources and cites them | yes (2) |

Print the real graph any time with `build_graph().get_graph().draw_mermaid()`.

**State and reducers (`agent/models.py`).** `AgentState` is a `TypedDict`. Most keys are simply
overwritten by whichever node wrote last. `timings_ms`, `warnings` and `sql_history` are declared with
`Annotated[..., reducer]`, which tells LangGraph to *combine* updates instead (merge dicts, concatenate
lists). That's how every node adds its own timing without knowing about the others.

### Design decision 1: plan and SQL in one call

The router doesn't just pick a label; it returns the SQL too. A separate "write SQL" call would add a
full model round trip to every stats question, and step 5 has a 4-second budget. So the worst case is
two model calls (plan, synthesize), plus a third only if the SQL fails.

### Design decision 2: SQL before RAG on "both"

The retrieval eval had two misses that RAG can't fix by itself:

- **q11, "Which rookie led the NBA in blocks...?"** names no player, so retrieval can't filter, and the
  embedding latched onto the wrong report. On the `both` route the graph runs SQL *first*
  (`ORDER BY bpg DESC` finds Wembanyama), and the `rag` node takes the player from the first SQL row
  to filter the search. Now the right section comes back.
- **q27, "Which player played 79 games in back-to-back seasons?"** is an aggregate across every player.
  No single report chunk holds it. It's a two-line SQL query (`GROUP BY player_id HAVING MIN(games) >= 79`).

### Design decision 3: structured outputs, then verify anyway

`ClaudeBrain` (`agent/llm.py`) calls `client.beta.messages.parse(..., output_format=Plan)`. The SDK
turns the Pydantic model into a JSON schema, the API constrains the reply to it, and the SDK parses it
back into a `Plan`. So there's no "please reply in JSON" prompting and no brittle parsing. The `route`
node still checks the plan: unknown player slugs are dropped, players the name matcher found
(`agent/entities.py`) are added, and a stats route with no SQL becomes a RAG route.

Other settings, and why:

- **Model `claude-opus-5-5` at `effort: "low"`.** Routing and short grounded answers don't need deep
  reasoning, and low effort keeps latency down. Change with `NBA_LLM_MODEL` / `NBA_LLM_EFFORT`.
- **`fallbacks: "default"`** (beta `server-side-fallback-2026-07-01`). If a safety classifier declines
  a request by mistake, the API retries on a fallback model inside the same call instead of failing.
- **The schema in the prompt is read from the database** (`describe_schema`), so it can't drift from
  the real tables.

### Design decision 4: the SQL tool assumes the SQL is hostile (`agent/sql_tool.py`)

The model writes the SQL, so it's treated as untrusted input. Four layers, and the tests try to get past
each one (`tests/test_sql_tool.py`):

1. **String check:** one statement, must start with `SELECT` or `WITH`. This only exists to give a clear
   error message. String checks alone can be fooled, for example `WITH x AS (SELECT 1) DELETE FROM players`
   starts with `WITH`.
2. **Read-only connection:** `file:...?mode=ro`. SQLite itself refuses writes.
3. **Authorizer:** `conn.set_authorizer(...)` is called by SQLite for every action while it *compiles*
   the query. Only SELECT, READ, FUNCTION and RECURSIVE are allowed, and `load_extension` is denied.
   This is what stops the `WITH ... DELETE` example, before anything runs.
4. **Limits:** a progress handler aborts after 2 seconds (a runaway recursive CTE), and results are
   capped at 200 rows.

The tool never raises: errors come back in `SQLResult.error`, which is what lets the graph route to
`repair_sql` instead of crashing.

### Design decision 5: citations by number, mapped back by code

Synthesis gets sources labelled `[S1]` (the SQL result, with its query) and `[R1]`..`[Rn]` (report
chunks, with their `sources` metadata, including "AI-drafted" where that's true). The model only writes
those short ids. The code maps them back to real `Citation` objects (report path, chunk id, or the SQL
that produced the numbers). The model never types a file path, so it can't invent one.

### Design decision 6: an offline brain

`OfflineBrain` implements the same three methods with a keyword router, SQL templates and a template
answer (`agent/offline.py`). It exists for three reasons:

- The agent, the eval and the tests all run with no API key (CI, or a fresh clone).
- **Graceful degradation:** if the Claude call fails (network, auth, refusal), the node catches it,
  records a warning in the response, and uses the offline path instead of returning an error.
- It's a **baseline**. The eval below shows why it isn't good enough on its own.

### Routing eval (`eval/agent_queries.jsonl`, `nba-agent-eval`)

50 questions. Each lists the acceptable routes (some questions are fine as `rag` or `both`) and how to
check the evidence: report sections for retrieval, and strings the SQL rows must contain.

- **dev (40):** the 30 retrieval-eval questions plus 10 stat questions.
- **holdout (10):** written *after* the keyword router was frozen and never used to tune it.

Offline results:

| split | route accuracy | evidence found |
|---|---|---|
| dev | 100% | 100% |
| holdout | 60% | 60% |

Two lessons are in that table. First, routing fixes the retrieval misses: on the original 30
questions, evidence found goes from 93% (RAG only) to 100%. Second, the keyword router is **overfit**.
It was written while looking at the dev questions, so 100% there means little, and it misses 4 of 10 new
questions ("shot the best from three", "best scoring nights", "improve his efficiency", "best rebounder
among the guards"). That's a textbook case for a held-out split, and it's the reason Claude does the
routing. Run `nba-agent-eval --write` with credentials to get the Claude numbers.

### Tests (`tests/test_routing.py`, `tests/test_claude_brain.py`)

- **Router unit tests:** player and opponent matching edge cases ("Green" vs "a green light", two
  players named Tyrese), and the keyword router on clear-cut questions, including q11 and q27.
- **Graph wiring tests:** a `ScriptedBrain` returns a fixed plan and a `FakeCollection` stands in for
  Chroma, so the tests need no key and no embedding model. They use `graph.stream()` to record which nodes
  ran in which order: `rag` skips `sql`, `both` runs `sql` then `rag`, a broken query goes through
  `repair_sql` exactly once, `DROP TABLE` from the "model" never runs, and a failing router falls back.
- **Claude request tests:** an `httpx2.MockTransport` captures the HTTP request the SDK sends. They check
  the model, effort, JSON schema format and fallback header, and that the reply parses into `Plan`.

### Try it

```bash
nba-ask "Which rookie led the NBA in blocks and finished second for Defensive Player of the Year?"
nba-ask --offline "Which player played 79 games in back-to-back seasons?"
```

The JSON has `route`, `players`, `answer`, `citations`, `sql`, `mode`, `latency_ms`, `timings_ms` (per
node) and `warnings`. That's the response body FastAPI will return in step 5.

## Stage 9: The HTTP service (`src/nba_agent/api/`)

Up to now the agent was a Python object (`Agent().ask(...)`) and a CLI. This stage puts it behind an
HTTP API so any client (a web page, a notebook, `curl`) can use it.

### What FastAPI is, in one paragraph

FastAPI maps Python functions to URLs. You declare what a request body looks like as a Pydantic model,
and FastAPI parses the JSON, validates it (bad input gets an automatic `422` with the reason), and
calls your function with a typed object. You declare the response model the same way, and FastAPI
validates your return value and serializes it to JSON. From those same models it generates an OpenAPI
schema and an interactive docs page at `/docs`. It runs on **uvicorn**, the actual web server (an ASGI
server) that listens on the port and hands requests to the app.

### The endpoints (`api/app.py`, `api/schemas.py`)

| endpoint | body | returns |
|---|---|---|
| `POST /query` | `{"question": "..."}` (3 to 500 chars) | `AgentResponse`: answer, route, players, citations, sql, mode, latency_ms, timings_ms, warnings |
| `GET /health` | | status, mode (claude/offline), model, players, games, chunks, startup_ms, uptime_s |
| `GET /docs` | | interactive docs, generated from the models |

The response model of `/query` **is** `AgentResponse` from `agent/models.py`, the one step 4 built.
There is no second "API version" of the shape to keep in sync, and `tests/test_api.py` checks that the
OpenAPI schema points at it.

### Design decision 1: load once, at startup

Building the agent is the slow part: compiling the graph, opening Chroma, and the first embedding call,
which loads the ~80 MB ONNX model (about 0.4 s). FastAPI's **lifespan** hook runs once when the server
starts, before it accepts requests. `create_app()` does all the loading there and stores the agent on
`app.state`, and every request reuses it. A test (`test_agent_is_loaded_once_not_per_request`) counts
the loader calls to prove it. The hook also runs one warm-up search so request #1 isn't the slow one.

`create_app(loader=...)` takes the loader as an argument. Production uses the real one; the tests pass
one that builds the agent with a scripted brain and a fake vector store. That's **dependency injection**,
the same trick the step-4 graph tests used, one level up.

### Design decision 2: a sync endpoint, on purpose

FastAPI accepts `async def` or plain `def` endpoints. `async def` runs on the event loop, the single
thread that serves every connection, so any blocking call inside it (the anthropic SDK, SQLite, Chroma
are all blocking) freezes the whole server until it returns. A plain `def` endpoint runs in a worker
thread pool instead. So `query()` is `def`. With 4 concurrent clients the offline benchmark still
answers every request, at about 630 ms p50 instead of 190 ms, because CPU-bound embedding work shares
the cores.

### Design decision 3: two latency numbers, both logged

- **`latency_ms` in the body** is measured by `Agent.ask()` around the graph. `timings_ms` splits it per
  node (`route`, `sql_1`, `repair_sql`, `rag`, `synthesize`), so you can see *where* the time goes.
- **`X-Process-Time-Ms` header** is measured by an HTTP **middleware** (a function that wraps every
  request) around the whole request, including validation and JSON encoding.

Every request also gets an `X-Request-ID` (yours if you send one) and one log line. `/query` adds a
JSON log line with the route, mode, latency, per-node timings and an `over_target` flag, so finding
slow questions in the logs is a `grep over_target\": true`.

### Design decision 4: fail soft, then fail clearly

Step 4 already made model failures degrade: if Claude is down or the key is wrong, the node falls back
to the offline brain and adds a warning. The API keeps that: you get a `200` with `mode: "offline"`
and the reason in `warnings` (`test_model_outage_degrades_instead_of_failing`). Two additions here:

- **A per-call timeout** (`NBA_LLM_TIMEOUT`, default 20 s, and 1 retry instead of the SDK's 10 minutes
  and 2 retries). A hung call now fails fast and falls back instead of holding a request open.
- **A catch-all exception handler**. Anything the graph doesn't catch is a real bug; it's logged with a
  stack trace and returned as JSON `{"detail": ..., "request_id": ...}` with a `500`, so the client can
  quote the request id.

## Stage 10: Latency benchmark (`eval/latency_bench.py`, `nba-bench`)

The target is "structured JSON responses in under 4.0 s". The benchmark sends the 50 eval questions to
a running server and reports p50, p95 and max, the share under 4.0 s, a breakdown by route, and mean
time per graph node. It times the request from the **client** side, since that's what a user waits for.

**Why p95 and not the average?** Averages hide the slow tail. "p95 = 3.2 s" means 95% of questions
were answered in 3.2 s or less; that's the number to hold under 4.0 s.

Offline results (keyword router, no model calls), 150 requests, one client
([eval/latency_offline.md](../eval/latency_offline.md)):

| p50 | p95 | max | under 4.0 s |
|---|---|---|---|
| 193 ms | 251 ms | 431 ms | 100% |

In offline mode almost all of it is the `rag` node (~200 ms: embedding the query and searching Chroma, once per player).
SQL questions take under 10 ms.

**Claude mode, measured.** Dev ran the benchmark against the API on their own machine with an API key
(`claude-opus-5-5`, effort low, 100 requests; [eval/latency_claude.md](../eval/latency_claude.md)):

| p50 | p95 | max | under 4.0 s |
|---|---|---|---|
| 5.6 s | 8.5 s | 15.2 s | 13% |

| node | mean |
|---|---|
| synthesize | 3.3 s |
| route | 1.9 s |
| rag | 0.7 s |
| sql | 6 ms |
| repair_sql (when it fires) | 4.0 s |

So **Claude mode misses the 4.0 s target**. The breakdown shows why: two model calls run one after the
other, and writing the answer (`synthesize`) is the bigger one because output tokens are generated one
by one. `both` questions are slowest (p95 11.3 s), since they also do the most work and are the ones
most likely to need `repair_sql`. This is what `timings_ms` is for: without the per-node split you'd
only know "it's slow", not where.

Speeding it up was left for later. If you pick it up, the levers, from least to most change:

1. **Shorter answers.** Ask for a length limit in `SYNTH_SYSTEM`. Fewer output tokens is the most direct
   cut to `synthesize`.
2. **Prompt caching** on the router's system prompt (instructions, schema and roster are the same on
   every call), which cuts the time to the first token of `route`.
3. **Fast mode** (`speed="fast"`) on Claude Opus 5.5: same model, faster output, higher price.
4. **A faster model** for one or both calls (`NBA_LLM_MODEL`), then re-run `nba-agent-eval` to check that
   routing accuracy held up.
5. **Fewer repairs.** Look at which questions hit `repair_sql` in the logs and fix the prompt for them.
6. **Embed the query once per question** instead of once per player in `retrieval_tool.py` (the `rag` node).

Change one thing at a time and re-run `nba-bench` and `nba-agent-eval`, so you know what each change
bought and what it cost in accuracy.

## Stage 11: Docker (`Dockerfile`, `docker-compose.yml`)

A Docker **image** is a frozen filesystem with everything the app needs (Python, the libraries, the
code, the data). A **container** is a running copy of it. The point is that "works on my machine" turns
into "works on any machine with Docker".

How the `Dockerfile` is built, step by step:

1. **Two stages.** The `builder` stage creates a virtualenv and `pip install`s the dependencies. The final
   stage starts from a fresh `python:3.13-slim` and copies only the finished virtualenv over, so pip's
   leftovers never reach the image.
2. **Layer caching.** Each instruction is a cached layer. `pyproject.toml` is copied and installed
   *before* the rest of the code, so editing code doesn't re-download every dependency.
3. **Data baked in.** `data/nba.sqlite` and the 60 reports are copied in, then `RUN python -m
   nba_agent.rag.index` builds the Chroma index **during the build**. That also downloads the embedding
   model into the image. So a container never downloads anything at startup, starts in about a second,
   and every container has the same index. (`data/chroma` is in `.dockerignore`, so your local index
   never leaks into the image.)
4. **Non-root user.** The app runs as `app` (uid 10001), not root.
5. **Healthcheck.** Docker calls `/health` every 30 s and marks the container `healthy` or `unhealthy`.
6. **One process.** `uvicorn` with one worker; requests run in its thread pool. Each extra worker would
   load its own copy of the embedding model, so scale by running more containers instead.

`docker-compose.yml` is the "how to run it" file: build the image, map port 8000, and pass settings in
as environment variables. The API key comes from your shell or a `.env` file (git-ignored and
docker-ignored), never from the image, so the image is safe to share. With no key the container runs
in offline mode.

The image is about 1.4 GB, mostly onnxruntime, ChromaDB and pandas. It was built and run in the build
sandbox: `/health` reported 2,586 games and 383 chunks, the container went `healthy`, and the offline
benchmark through the container gave p50 180 ms and p95 221 ms.

### Tests (`tests/test_api.py`)

12 tests, using FastAPI's `TestClient` as a context manager so the lifespan runs just like under uvicorn:
health contents, the `/query` body validates as `AgentResponse` with the right citations, latency
headers and the log line, load-once, `422` on bad bodies, graceful degradation, JSON `500`, the OpenAPI
schema, and the benchmark's percentile math.

### Try it

```bash
nba-serve --offline                       # http://127.0.0.1:8000/docs for the interactive page
curl -s localhost:8000/query -H 'content-type: application/json' \
     -d '{"question": "Which rookie led the NBA in blocks?"}' | python -m json.tool
docker compose up --build                 # same API, in a container
```
