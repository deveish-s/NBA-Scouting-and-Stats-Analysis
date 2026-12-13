# NBA Scouting & Stats Analysis Agent

An agent that answers basketball questions by combining **SQL over player game logs** with
**retrieval over scouting reports**, and cites where each claim came from.

Current status: the data layer, RAG index and LangGraph agent are done. The FastAPI/Docker service
comes next.

| component | status | numbers |
|---|---|---|
| Game logs in SQLite | done | 20 players, **2,586 games** (2022-23 and 2023-24 regular season) |
| Scouting reports | done | **60 reports** (3 per player) |
| ChromaDB index | done | **383 chunks** with citation metadata |
| Retrieval eval | done | 30 queries: **93% hit@5**, 93% hit@3, 77% hit@1 |
| LangGraph router agent | done | routes to SQL, RAG or both; safe SQL tool; cited answers; 50-question routing eval |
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
nba-ask "How does SGA generate steals?"   # ask the agent; prints the JSON response
nba-agent-eval --write        # routing + evidence eval over 50 questions
pytest
```

`data/nba.sqlite` is committed, so you can skip `nba-ingest`. The Chroma index is not committed;
build it with `nba-index`.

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
scripts/generate_season_reviews.py
data/nba.sqlite               game logs
data/reports/<player>/        offense.md, defense.md, season-review-2023-24.md
eval/queries.jsonl            30 labelled test queries
eval/results.md               tuning results and caveats
eval/agent_queries.jsonl      50 routing questions (40 dev, 10 held out)
eval/agent_results_*.md       agent eval output per mode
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
