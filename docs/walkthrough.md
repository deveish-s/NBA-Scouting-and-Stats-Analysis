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
```

## Stage 0: Project layout

- `src/nba_agent/` is an installable package (`pip install -e .`). Using the `src/` layout means tests
  import the installed package, not whatever happens to be in the current folder.
- `config.py` holds every path and tunable. Each one can be overridden with an environment variable
  (`NBA_DB_PATH`, `NBA_CHUNK_MAX_WORDS`, and so on). Docker and FastAPI will need this later.
- `pyproject.toml` registers three commands: `nba-ingest`, `nba-index` and `nba-eval`.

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

## What comes next

1. **FastAPI:** `POST /query` returns `AgentResponse` as JSON. Compile the graph once at startup (the
   first retrieval loads the ONNX embedding model, about 0.4 s), and log `timings_ms` to see where the
   4-second budget goes.
2. **Docker:** the image bakes in `nba.sqlite` and builds the Chroma index at startup.
