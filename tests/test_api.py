"""API tests: the real FastAPI app and the real LangGraph, with a scripted brain and a
fake vector store injected through ``create_app(loader=...)``. No API key, no embedding model.

``TestClient`` used as a context manager runs the app's lifespan (startup and shutdown),
the same way uvicorn does, so these also check that the agent is loaded once at startup.
"""
import logging

import pytest
from fastapi.testclient import TestClient

from nba_agent.agent.graph import Agent
from nba_agent.agent.models import AgentResponse
from nba_agent.api.app import create_app
from test_routing import CHUNKS, FakeCollection, ScriptedBrain, plan

JOKIC_SQL = "SELECT name, season, ppg FROM player_season_averages WHERE slug = 'nikola-jokic'"


class CountingLoader:
    def __init__(self, brain):
        self.brain, self.calls = brain, 0

    def __call__(self):
        self.calls += 1
        col = FakeCollection(CHUNKS)
        col.count = lambda: len(CHUNKS)
        return Agent(self.brain, collection=col), col


@pytest.fixture
def make_client():
    clients = []

    def _make(brain=None, **kw):
        loader = CountingLoader(brain or ScriptedBrain(plan("both", sql=JOKIC_SQL, players=["nikola-jokic"])))
        client = TestClient(create_app(loader), **kw)
        client.__enter__()
        clients.append(client)
        return client, loader

    yield _make
    for c in clients:
        c.__exit__(None, None, None)


def test_health_reports_what_was_loaded(make_client):
    client, _ = make_client()
    body = client.get("/health").json()
    assert body["status"] == "ok" and body["mode"] == "claude"
    assert body["players"] == 20 and body["chunks"] == len(CHUNKS)
    assert body["games"] > 1500


def test_query_returns_agent_response_json(make_client):
    client, _ = make_client()
    r = client.post("/query", json={"question": "How good was Jokic in 2023-24?"})
    assert r.status_code == 200
    body = AgentResponse.model_validate(r.json())  # the body *is* the agent's Pydantic model
    assert body.route == "both" and body.players == ["nikola-jokic"]
    assert [c.id for c in body.citations] == ["S1", "R1"]
    assert body.citations[0].kind == "sql" and "player_season_averages" in body.citations[0].sql
    assert body.citations[1].source == "data/reports/nikola-jokic/defense.md"
    assert body.sql == [JOKIC_SQL]
    assert body.latency_ms >= 0 and {"route", "sql_1", "rag", "synthesize"} <= set(body.timings_ms)


def test_latency_headers_and_log_line(make_client, caplog):
    client, _ = make_client()
    with caplog.at_level(logging.INFO, logger="nba_agent.api"):
        r = client.post("/query", json={"question": "Jokic stats"}, headers={"X-Request-ID": "abc123"})
    assert r.headers["X-Request-ID"] == "abc123"
    assert float(r.headers["X-Process-Time-Ms"]) >= r.json()["latency_ms"]
    line = next(m for m in caplog.messages if m.startswith("query "))
    assert '"id": "abc123"' in line and '"route": "both"' in line and '"timings_ms"' in line


def test_agent_is_loaded_once_not_per_request(make_client):
    client, loader = make_client()
    for _ in range(3):
        client.post("/query", json={"question": "Jokic stats"})
    assert loader.calls == 1


@pytest.mark.parametrize("payload", [{}, {"question": ""}, {"question": "x" * 501}, {"q": "Jokic"}])
def test_invalid_body_is_422(make_client, payload):
    client, _ = make_client()
    assert client.post("/query", json=payload).status_code == 422


def test_model_outage_degrades_instead_of_failing(make_client):
    client, _ = make_client(ScriptedBrain(plan("rag"), fail_plan=True))
    r = client.post("/query", json={"question": "Who should guard Luka Doncic?"})
    assert r.status_code == 200
    assert r.json()["mode"] == "offline" and any("router failed" in w for w in r.json()["warnings"])


def test_unexpected_error_is_json_500(make_client):
    client, _ = make_client(raise_server_exceptions=False)

    def broken(question):
        raise RuntimeError("boom")

    client.app.state.agent.ask = broken  # simulate a bug the graph's own fallbacks don't catch
    r = client.post("/query", json={"question": "anything at all"})
    assert r.status_code == 500
    assert r.json()["detail"] == "internal error: RuntimeError" and r.json()["request_id"]


def test_openapi_schema_documents_the_response(make_client):
    client, _ = make_client()
    schema = client.get("/openapi.json").json()
    ok = schema["paths"]["/query"]["post"]["responses"]["200"]["content"]["application/json"]["schema"]
    assert ok["$ref"].endswith("/AgentResponse")
    assert "Citation" in schema["components"]["schemas"]


# ---- the latency benchmark's math -------------------------------------------------

def test_bench_summary_percentiles_and_target():
    from nba_agent.eval.latency_bench import _pct, summarize

    assert _pct(list(range(1, 101)), 50) == 50 and _pct(list(range(1, 101)), 95) == 95
    rows = [{"question": "q", "client_ms": ms, "error": None, "agent_ms": ms - 1, "route": "rag",
             "mode": "claude", "timings_ms": {"route": 1.0, "sql_1": 2.0}, "warnings": 0}
            for ms in (1000, 2000, 3000, 5000)]
    rows.append({"question": "q", "client_ms": 60000, "error": "TimeoutError"})
    s = summarize(rows)
    assert s["errors"] == 1 and s["under_target"] == 0.6  # 3 of 5: errors count as misses
    assert s["max_ms"] == 5000 and s["node_mean_ms"] == {"route": 1.0, "sql": 2.0}
