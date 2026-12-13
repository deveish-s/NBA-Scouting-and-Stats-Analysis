"""Routing tests.

Part 1 checks the offline keyword router on clear-cut questions.
Part 2 checks the graph's wiring with a scripted brain and a fake vector store,
so it needs no API key and no embedding model: which nodes run, in what order,
and what each one hands to the next.
"""
import pytest

from nba_agent.agent.entities import find_opponent, find_players
from nba_agent.agent.graph import Agent, build_graph
from nba_agent.agent.models import Draft, Plan
from nba_agent.agent.offline import rule_plan
from nba_agent.agent.sql_tool import run_sql


# ---- Part 1: entity matching and the keyword router ------------------------------

@pytest.mark.parametrize("text, expected", [
    ("How does SGA generate steals?", ["shai-gilgeous-alexander"]),
    ("Luka Dončić vs the Celtics", ["luka-doncic"]),
    ("LeBron James or James Harden?", ["lebron-james", "james-harden"]),
    ("Draymond Green's passing", ["draymond-green"]),
    ("a green light from deep", []),
    ("Ant-Man and Book", ["anthony-edwards", "devin-booker"]),
    ("Tyrese is a great name", []),  # two Tyreses on the roster: first names never match
])
def test_find_players(text, expected):
    assert find_players(text) == expected


def test_find_opponent():
    assert find_opponent("Tatum against the Knicks") == "NYK"
    assert find_opponent("Jokic vs BOS") == "BOS"
    assert find_opponent("a heat check three") is None


@pytest.mark.parametrize("question, route", [
    ("How does SGA generate steals on defense?", "rag"),
    ("Who should guard Luka Doncic?", "rag"),
    ("What did Nikola Jokic average in 2023-24?", "sql"),
    ("Which player played 79 games in back-to-back seasons?", "sql"),  # known RAG miss q27
    ("Which rookie led the NBA in blocks and finished second for Defensive Player of the Year?", "both"),  # q11
    ("How many games did Kevin Durant miss in 2022-23 and why?", "both"),
])
def test_rule_router(question, route):
    assert rule_plan(question).route == route


def test_rule_router_sql_answers_the_known_rag_misses():
    q27 = rule_plan("Which player has never missed time and played 79 games in back-to-back seasons?")
    assert run_sql(q27.sql).rows[0][0] == "Anthony Edwards"
    q11 = rule_plan("Which rookie led the NBA in blocks and finished second for Defensive Player of the Year?")
    assert run_sql(q11.sql).rows[0][0] == "Victor Wembanyama"


def test_stats_question_without_template_falls_back_to_rag():
    plan = rule_plan("Rank the vibes of every jersey")  # stat word, nothing to compute
    assert plan.route == "rag" and plan.sql is None


# ---- Part 2: graph wiring with a scripted brain ----------------------------------

class FakeCollection:
    """Stands in for a Chroma collection: returns canned chunks, honours the player filter."""

    def __init__(self, chunks):
        self.chunks = chunks
        self.calls = []

    def query(self, query_texts, n_results, where=None):
        self.calls.append(where)
        rows = [c for c in self.chunks if not where or c["player_slug"] == where["player_slug"]][:n_results]
        return {"ids": [[c["id"] for c in rows]], "documents": [[c["text"] for c in rows]],
                "distances": [[0.2] * len(rows)],
                "metadatas": [[{"player": c["player"], "player_slug": c["player_slug"], "report_title": "Defense",
                                "section": "Defensive Role", "source_path": f"data/reports/{c['player_slug']}/defense.md",
                                "sources": "test"} for c in rows]]}


CHUNKS = [
    {"id": "victor-wembanyama/defense#defensive-role-0", "player": "Victor Wembanyama",
     "player_slug": "victor-wembanyama", "text": "Wemby | Defense\nLed the NBA in blocks."},
    {"id": "nikola-jokic/defense#defensive-role-0", "player": "Nikola Jokic",
     "player_slug": "nikola-jokic", "text": "Jokic | Defense\nNot a rim protector."},
]


class ScriptedBrain:
    """Returns a fixed plan and records every call, so tests can assert on the flow."""
    name = "claude"

    def __init__(self, plan: Plan, repaired_sql: str | None = None, fail_plan=False):
        self._plan, self.repaired_sql, self.fail_plan = plan, repaired_sql, fail_plan
        self.calls = []

    def plan(self, question, schema, roster, hint_players):
        self.calls.append("plan")
        if self.fail_plan:
            raise ConnectionError("no network")
        return self._plan

    def repair_sql(self, question, schema, sql, error):
        self.calls.append("repair_sql")
        return self.repaired_sql

    def synthesize(self, question, sources, sql_markdown, hits):
        self.calls.append("synthesize")
        self.sources = sources
        return Draft(answer="Answer [S1] [R1]", used_sources=["S1", "R1"])


def plan(route, sql=None, players=()):
    return Plan(route=route, players=list(players), sql=sql, search_query="q", reasoning="test")


def nodes_run(brain, question="q"):
    """Stream the graph and return the node names in the order they ran."""
    graph = build_graph(brain, collection=FakeCollection(CHUNKS))
    return [name for step in graph.stream({"question": question}) for name in step]


def test_rag_route_skips_sql():
    assert nodes_run(ScriptedBrain(plan("rag", players=["nikola-jokic"]))) == ["route", "rag", "synthesize"]


def test_sql_route_skips_rag():
    assert nodes_run(ScriptedBrain(plan("sql", sql="SELECT 1"))) == ["route", "sql", "synthesize"]


def test_both_route_runs_sql_then_rag():
    assert nodes_run(ScriptedBrain(plan("both", sql="SELECT 1"))) == ["route", "sql", "rag", "synthesize"]


def test_both_route_uses_player_found_by_sql():
    """q11: the question names no player; SQL finds Wembanyama; retrieval is filtered to him."""
    sql = "SELECT name, bpg FROM player_season_averages WHERE season = '2023-24' ORDER BY bpg DESC LIMIT 5"
    col = FakeCollection(CHUNKS)
    agent = Agent(ScriptedBrain(plan("both", sql=sql)), collection=col)
    res = agent.ask("Which rookie led the NBA in blocks?")
    assert res.players == ["victor-wembanyama"]
    assert col.calls == [{"player_slug": "victor-wembanyama"}]
    assert [c.chunk_id for c in res.citations if c.kind == "report"] == ["victor-wembanyama/defense#defensive-role-0"]


def test_failed_sql_is_repaired_once():
    brain = ScriptedBrain(plan("sql", sql="SELECT nope FROM nowhere"), repaired_sql="SELECT 1")
    assert nodes_run(brain) == ["route", "sql", "repair_sql", "sql", "synthesize"]


def test_repair_gives_up_after_one_try():
    brain = ScriptedBrain(plan("sql", sql="SELECT nope FROM nowhere"), repaired_sql="SELECT still_broken")
    assert nodes_run(brain) == ["route", "sql", "repair_sql", "sql", "synthesize"]
    assert brain.calls.count("repair_sql") == 1


def test_unsafe_sql_from_model_never_runs():
    brain = ScriptedBrain(plan("sql", sql="DROP TABLE players"))
    res = Agent(brain, collection=FakeCollection(CHUNKS)).ask("q")
    assert res.sql == ["DROP TABLE players"]
    assert "rejected" in brain.sources
    assert run_sql("SELECT COUNT(*) FROM players").rows[0][0] == 20


def test_unknown_slugs_dropped_and_named_players_added():
    brain = ScriptedBrain(plan("rag", players=["not-a-player"]))
    res = Agent(brain, collection=FakeCollection(CHUNKS)).ask("Is Jokic a rim protector?")
    assert res.players == ["nikola-jokic"]


def test_router_failure_falls_back_to_keyword_router():
    brain = ScriptedBrain(plan("rag"), fail_plan=True)
    res = Agent(brain, collection=FakeCollection(CHUNKS)).ask("What did Nikola Jokic average in 2023-24?")
    assert res.mode == "offline" and res.route == "sql"
    assert "synthesize" not in brain.calls  # offline answer, no model call after a failed router
    assert res.warnings and "keyword router" in res.warnings[0]


def test_response_shape():
    res = Agent(ScriptedBrain(plan("both", sql="SELECT 1 AS one", players=["nikola-jokic"])),
                collection=FakeCollection(CHUNKS)).ask("q")
    assert [c.id for c in res.citations] == ["S1", "R1"]
    assert res.citations[0].sql == "SELECT 1 AS one"
    assert set(res.timings_ms) == {"route", "sql_1", "rag", "synthesize"}
    assert res.latency_ms >= 0
