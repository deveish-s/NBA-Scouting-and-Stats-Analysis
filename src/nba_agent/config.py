"""Central paths and settings. Override any of them with environment variables."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.getenv("NBA_DATA_DIR", ROOT / "data"))
DB_PATH = Path(os.getenv("NBA_DB_PATH", DATA_DIR / "nba.sqlite"))
REPORTS_DIR = Path(os.getenv("NBA_REPORTS_DIR", DATA_DIR / "reports"))
CHROMA_DIR = Path(os.getenv("NBA_CHROMA_DIR", DATA_DIR / "chroma"))
RAW_DIR = DATA_DIR / "raw"
EVAL_DIR = Path(os.getenv("NBA_EVAL_DIR", ROOT / "eval"))

COLLECTION_NAME = os.getenv("NBA_COLLECTION", "scouting_reports")
SEASONS = ("2022-23", "2023-24")

# Chunking defaults (chosen by the retrieval eval, see eval/results.md)
CHUNK_MAX_WORDS = int(os.getenv("NBA_CHUNK_MAX_WORDS", "60"))
CHUNK_OVERLAP_WORDS = int(os.getenv("NBA_CHUNK_OVERLAP_WORDS", "10"))
TOP_K = int(os.getenv("NBA_TOP_K", "5"))
RETRIEVAL_MODE = os.getenv("NBA_RETRIEVAL_MODE", "dense")  # "dense" or "hybrid"
