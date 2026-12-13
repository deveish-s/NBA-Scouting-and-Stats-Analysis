"""ChromaDB index over scouting report chunks, plus retrieval with citations."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import chromadb
from chromadb.utils.embedding_functions import DefaultEmbeddingFunction

from nba_agent import config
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


def get_collection(client: chromadb.ClientAPI | None = None, name: str = config.COLLECTION_NAME):
    return (client or get_client()).get_collection(name, embedding_function=_EMBED)


def retrieve(query: str, k: int = config.TOP_K, player_slug: str | None = None, collection=None) -> list[Hit]:
    col = collection or get_collection()
    where = {"player_slug": player_slug} if player_slug else None
    res = col.query(query_texts=[query], n_results=k, where=where)
    return [
        Hit(chunk_id=i, text=d, score=1 - dist, metadata=m)
        for i, d, dist, m in zip(res["ids"][0], res["documents"][0], res["distances"][0], res["metadatas"][0])
    ]
