"""The index builds itself on first use, so a fresh clone (or a host where only the
Docker image has an index) can run nba-ask / nba-agent-eval without nba-index first."""
import chromadb
import pytest
from chromadb.errors import NotFoundError

from nba_agent.rag import store


def test_missing_collection_is_built_on_first_use(monkeypatch):
    built = {}

    def fake_build(chunks, client, name):
        built["n"], built["name"] = len(chunks), name
        return client.create_collection(name)

    monkeypatch.setattr(store, "build_collection", fake_build)
    client = chromadb.EphemeralClient()
    store.get_collection(client, name="missing_test")
    assert built["name"] == "missing_test" and built["n"] > 300  # every report chunked


def test_build_if_missing_false_still_raises():
    with pytest.raises(NotFoundError):
        store.get_collection(chromadb.EphemeralClient(), name="missing_test_2", build_if_missing=False)
