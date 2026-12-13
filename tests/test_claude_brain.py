"""ClaudeBrain against a mocked HTTP transport: checks the request we send and
that structured output parses into our Pydantic models. No network, no API key."""
import json

import anthropic
import httpx2

from nba_agent.agent.llm import ClaudeBrain, OfflineBrain, default_brain


def client_returning(payload: dict, seen: dict):
    def handler(request):
        seen["body"] = json.loads(request.content)
        seen["beta"] = request.headers.get("anthropic-beta")
        return httpx2.Response(200, json={
            "id": "msg_test", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
            "content": [{"type": "text", "text": json.dumps(payload)}],
            "stop_reason": "end_turn", "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}})
    return anthropic.Anthropic(api_key="test", http_client=anthropic.DefaultHttpxClient(
        transport=httpx2.MockTransport(handler)))


def test_plan_request_and_parse():
    seen = {}
    brain = ClaudeBrain(client=client_returning(
        {"route": "both", "players": ["nikola-jokic"], "sql": "SELECT 1", "search_query": "Jokic passing",
         "reasoning": "needs both"}, seen))
    plan = brain.plan("Jokic passing and assists", "<schema>", "<roster>", ["nikola-jokic"])
    assert plan.route == "both" and plan.players == ["nikola-jokic"]
    body = seen["body"]
    assert body["model"] == "claude-opus-5-5"
    assert body["output_config"]["effort"] == "low"
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert body["fallbacks"] == "default" and "server-side-fallback" in seen["beta"]
    assert "<schema>" in body["system"] and "nikola-jokic" in body["messages"][0]["content"]


def test_synthesize_parse():
    seen = {}
    brain = ClaudeBrain(client=client_returning({"answer": "26.4 ppg [S1]", "used_sources": ["S1"]}, seen))
    draft = brain.synthesize("q", "[S1] ...", "| a |", [])
    assert draft.answer == "26.4 ppg [S1]" and draft.used_sources == ["S1"]


def test_default_brain_respects_env(monkeypatch):
    monkeypatch.setenv("NBA_LLM", "offline")
    assert isinstance(default_brain(), OfflineBrain)
    monkeypatch.setenv("NBA_LLM", "claude")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    assert isinstance(default_brain(), ClaudeBrain)
