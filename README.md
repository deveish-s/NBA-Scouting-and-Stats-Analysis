# NBA Scouting & Stats Analysis Agent

An agent that answers basketball questions by combining **SQL over player game logs** with
**retrieval over scouting reports**, and cites where each claim came from.

Current status: the data layer and RAG foundation are done. The LangGraph agent and the FastAPI/Docker
service come next.

| component | status | numbers |
|---|---|---|
| Game logs in SQLite | done | 20 players, **2,586 games** (2022-23 and 2023-24 regular season) |
| Scouting reports | done | **60 reports** (3 per player) |
| ChromaDB index | done | **383 chunks** with citation metadata |
| Retrieval eval | done | 30 queries: **93% hit@5**, 93% hit@3, 77% hit@1 |
| LangGraph router agent | next | |
| FastAPI + Docker | next | |

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'

nba-ingest                    # game logs via nba_api (needs stats.nba.com)
nba-ingest --source mirror    # or: the same NBA.com box scores from a GitHub CSV mirror
python scripts/generate_season_reviews.py
nba-index                     # chunk + embed + store in data/chroma
nba-eval                      # retrieval metrics; --sweep to tune, --show-misses to debug
pytest
```

`data/nba.sqlite` is committed, so you can skip `nba-ingest`. The Chroma index is not committed;
build it with `nba-index`.

```python
from nba_agent.rag.store import retrieve
for hit in retrieve("Can Bam Adebayo shoot threes?", k=3):
    print(hit.score, hit.citation)
```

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
scripts/generate_season_reviews.py
data/nba.sqlite               game logs
data/reports/<player>/        offense.md, defense.md, season-review-2023-24.md
eval/queries.jsonl            30 labelled test queries
eval/results.md               tuning results and caveats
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
