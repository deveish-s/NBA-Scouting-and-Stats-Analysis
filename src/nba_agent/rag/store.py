"""ChromaDB index over scouting report chunks, plus retrieval with citations."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import sys

import chromadb
from chromadb.errors import NotFoundError
from chromadb.utils.embedding_functions import DefaultEmbeddingFunction

from nba_agent import config
from nba_agent.rag.bm25 import BM25, reciprocal_rank_fusion
from nba_agent.rag.chunking import Chunk

# all-MiniLM-L6-v2 (ONNX, 384-dim) runs locally on CPU: no API key needed.
_EMBED = DefaultEmbeddingFunction()


@dataclass
class Hit:
    chunk_id: str
    text: str
    score: float  # cosine similarity, higher is better
    metadata: dict

    @property
    def citation(self) -> str:
        m = self.metadata
        return f"[{m['player']} - {m['report_title']} - {m['section']}]({m['source_path']})"


def get_client(path: Path = config.CHROMA_DIR) -> chromadb.ClientAPI:
    return chromadb.PersistentClient(path=str(path))


def build_collection(chunks: list[Chunk], client: chromadb.ClientAPI | None = None,
                     name: str = config.COLLECTION_NAME):
    client = client or get_client()
    try:
        client.delete_collection(name)
    except Exception:
        pass
    col = client.create_collection(name, embedding_function=_EMBED, metadata={"hnsw:space": "cosine"})
    for i in range(0, len(chunks), 256):
        batch = chunks[i:i + 256]
        col.add(ids=[c.chunk_id for c in batch], documents=[c.text for c in batch],
                metadatas=[c.metadata for c in batch])
    return col


def get_collection(client: chromadb.ClientAPI | None = None, name: str = config.COLLECTION_NAME,
                   build_if_missing: bool = True):
    """Open the report index. If it doesn't exist yet (a fresh clone, or a machine where
    only the Docker image has one), build it from data/reports first, so nba-ask,
    nba-agent-eval and nba-serve work without a separate nba-index step."""
    client = client or get_client()
    try:
        return client.get_collection(name, embedding_function=_EMBED)
    except NotFoundError:
        if not build_if_missing:
            raise
    from nba_agent.rag.chunking import chunk_corpus

    print(f"No Chroma index '{name}' at {config.CHROMA_DIR}; building it from {config.REPORTS_DIR} "
          "(one time, about 20 s)...", file=sys.stderr, flush=True)
    chunks = chunk_corpus(config.REPORTS_DIR, config.CHUNK_MAX_WORDS, config.CHUNK_OVERLAP_WORDS)
    return build_collection(chunks, client, name=name)


_BM25_CACHE: dict[int, BM25] = {}


def _bm25_for(col) -> BM25:
    key = id(col)
    if key not in _BM25_CACHE:
        data = col.get(include=["documents"])
        _BM25_CACHE[key] = BM25(data["ids"], data["documents"])
    return _BM25_CACHE[key]


def retrieve(query: str, k: int = config.TOP_K, player_slug: str | None = None, collection=None,
             mode: str = config.RETRIEVAL_MODE, candidates: int = 20) -> list[Hit]:
    """Top-k chunks for a query.

    mode="dense": cosine similarity over MiniLM embeddings only.
    mode="hybrid": take the top `candidates` from dense and from BM25, then
    merge the two rankings with reciprocal rank fusion.
    """
    col = collection or get_collection()
    where = {"player_slug": player_slug} if player_slug else None
    n = k if mode == "dense" else max(k, candidates)
    res = col.query(query_texts=[query], n_results=n, where=where)
    dense = {
        i: Hit(chunk_id=i, text=d, score=1 - dist, metadata=m)
        for i, d, dist, m in zip(res["ids"][0], res["documents"][0], res["distances"][0], res["metadatas"][0])
    }
    if mode == "dense":
        return list(dense.values())[:k]

    lexical = [i for i, _ in _bm25_for(col).search(query, k=candidates * 3)]
    if player_slug:
        lexical = [i for i in lexical if i.startswith(player_slug + "/")]
    fused = reciprocal_rank_fusion([list(dense), lexical[:candidates]])[:k]
    missing = [i for i in fused if i not in dense]
    if missing:
        extra = col.get(ids=missing, include=["documents", "metadatas"])
        for i, d, m in zip(extra["ids"], extra["documents"], extra["metadatas"]):
            dense[i] = Hit(chunk_id=i, text=d, score=0.0, metadata=m)
    return [dense[i] for i in fused]
