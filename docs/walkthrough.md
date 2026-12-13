# Build walkthrough

This walks through how the project is built, in the order it was built, and why each piece looks the
way it does. Read it with the code open next to it.

```
config/players.yaml ──► players.py ──► ingest.py ──► data/nba.sqlite ──► (SQL tool, later)
                                            │
                                            ▼
                   scripts/generate_season_reviews.py ──► data/reports/<player>/*.md
                                                               │
                                       rag/chunking.py ◄───────┘
                                            │
                                       rag/store.py ──► ChromaDB (data/chroma)
                                            │
                                  eval/retrieval_eval.py ──► eval/results.md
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

## What comes next

1. **LangGraph agent:** a router node classifies each question as stats (SQL), scouting (RAG) or both.
   The SQL node runs read-only queries through `db.connect(read_only=True)`. The RAG node calls
   `retrieve(...)` with the player filter. A synthesis node writes the answer with citations.
2. **FastAPI:** `POST /query` returns a Pydantic model (answer, citations, sql_used, latency_ms).
3. **Docker:** the image bakes in `nba.sqlite` and builds the Chroma index at startup.
