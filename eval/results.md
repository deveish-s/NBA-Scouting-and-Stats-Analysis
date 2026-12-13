# Retrieval eval results

**Setup:** 30 hand-labelled queries (`eval/queries.jsonl`) against 383 chunks from 60 reports.
Embeddings are all-MiniLM-L6-v2 (ONNX, CPU), cosine distance in ChromaDB.
A query is a hit@k if any of its top-k chunks belongs to a section labelled relevant.
Reproduce with `nba-eval --sweep` (about 1 minute on a laptop CPU). Raw numbers are in `sweep.json`.

## Chosen config

| setting | value |
|---|---|
| mode | dense |
| max words per chunk | 60 |
| overlap | 10 words |
| chunks | 383 |
| **hit@1** | **76.7%** (23/30) |
| **hit@3** | **93.3%** (28/30) |
| **hit@5** | **93.3%** (28/30) |
| MRR | 0.839 |

## What was tried

| step | change | hit@1 | hit@3 | hit@5 | MRR |
|---|---|---|---|---|---|
| 1 | baseline: dense, 60 words, no overlap, no aliases | 73% | 90% | 93% | 0.819 |
| 2 | add player nicknames to every chunk header ("SGA", "KD", "Wemby") | 73% | 93% | 93% | 0.822 |
| 3 | add 10-word overlap between chunks | **77%** | **93%** | **93%** | **0.839** |
| 4 | hybrid search: BM25 + dense with reciprocal rank fusion | 63% | 80% | 93% | 0.734 |

Full sweep with aliases (step 2 onward):

| mode | max words | overlap | chunks | hit@1 | hit@3 | hit@5 | MRR |
|---|---|---|---|---|---|---|---|
| dense | 40 | 0 | 474 | 73% | 93% | 93% | 0.822 |
| dense | 40 | 10 | 520 | 73% | 90% | 90% | 0.811 |
| dense | 60 | 0 | 383 | 73% | 93% | 93% | 0.822 |
| **dense** | **60** | **10** | **383** | **77%** | **93%** | **93%** | **0.839** |
| dense | 90+ | any | 320 | 73% | 93% | 93% | 0.817 |
| hybrid | 40 | 0 | 474 | 77% | 87% | 93% | 0.824 |
| hybrid | 60 | 10 | 383 | 63% | 80% | 93% | 0.734 |
| hybrid | 90+ | any | 320 | 70% | 83% | 90% | 0.771 |

Most report sections are 40-90 words, so any limit at or above 90 keeps each section whole
(320 chunks), and the rows above 90 are identical.

## Takeaways

- **Nicknames matter.** "How does SGA generate steals?" missed until aliases went into the chunk header.
  MiniLM has no idea that "SGA" means Shai Gilgeous-Alexander.
- **Hybrid search hurt here.** BM25 over-rewards the player name, which appears in every chunk for that
  player, so it promotes the wrong section of the right player. Hybrid would likely help with a larger,
  more varied corpus, or with the header excluded from the BM25 text. It stays available as
  `--mode hybrid` / `NBA_RETRIEVAL_MODE=hybrid`.
- **Remaining misses** (hit@5):
  - q11, "Which rookie led the NBA in blocks...": names no player, and the embedding latches onto
    "Defensive Player of the Year".
  - q27, "Which player ... played 79 games in back-to-back seasons?": a cross-player aggregate question.
    That belongs to the SQL tool, not RAG, which is exactly what the LangGraph router will be for.

## Caveats

The queries were written by the same author as the reports, after reading them, so they're easier
than real user questions. Treat 93% as an optimistic upper bound. Adding queries written by someone
who hasn't read the reports is the best next step for a more honest number.
