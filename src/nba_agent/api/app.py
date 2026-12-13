"""FastAPI service: ``POST /query`` runs the agent, ``GET /health`` reports readiness.

How a request flows:

    client ─► timing middleware ─► POST /query ─► Agent.ask() (the LangGraph) ─► AgentResponse JSON
                   │                                                                    │
                   └──── X-Request-ID, X-Process-Time-Ms headers + one log line ◄────────┘

Three choices worth knowing:

1. **Load once, at startup.** The ``lifespan`` hook compiles the graph, opens Chroma and
   runs one warm-up search (the first search loads the ONNX embedding model, ~0.4 s).
   Doing that per request would blow the latency budget before Claude is even called.
2. **A sync endpoint on purpose.** ``Agent.ask`` is blocking code (the anthropic SDK,
   SQLite, Chroma). Declaring the route with ``def`` instead of ``async def`` makes
   FastAPI run it in a worker thread, so one slow question doesn't freeze the server.
3. **Two latency numbers.** ``latency_ms`` in the body is the agent's own time (the
   graph). ``X-Process-Time-Ms`` is the whole HTTP request, including validation and JSON
   encoding. Both are logged, with the per-node ``timings_ms`` breakdown.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import time
import uuid
from contextlib import asynccontextmanager
from typing import Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from nba_agent import config
from nba_agent.agent.models import AgentResponse
from nba_agent.api.schemas import ErrorResponse, HealthResponse, QueryRequest

log = logging.getLogger("nba_agent.api")
LATENCY_TARGET_MS = 4000.0


def _load_agent():
    """Build the real agent: open the Chroma index (building it if missing) and compile the graph."""
    from nba_agent.agent.graph import Agent
    from nba_agent.rag import store

    try:
        collection = store.get_collection()
    except Exception:
        log.warning("no Chroma index at %s; building it now (run nba-index to do this ahead of time)",
                    config.CHROMA_DIR)
        from nba_agent.rag.index import main as build_index
        build_index([])
        collection = store.get_collection()
    collection.query(query_texts=["warm-up"], n_results=1)  # loads the embedding model now, not on request 1
    return Agent(collection=collection), collection


def _count_games(db_path=config.DB_PATH) -> int:
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
        return conn.execute("SELECT COUNT(*) FROM player_game_logs").fetchone()[0]


def _configure_logging() -> None:
    """Make our log lines visible under plain ``uvicorn`` too.

    uvicorn sets up handlers for its own loggers only, so without this our INFO lines
    would be dropped. If something already configured the root logger (``nba-serve``,
    pytest), leave it alone so lines aren't printed twice."""
    import os

    pkg = logging.getLogger("nba_agent")
    pkg.setLevel(os.getenv("LOG_LEVEL", "INFO").upper())
    if not logging.getLogger().handlers and not pkg.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        pkg.addHandler(handler)


def create_app(loader: Callable[[], tuple[object, object]] = _load_agent) -> FastAPI:
    """App factory. ``loader`` returns ``(agent, collection)``; tests pass a fake one."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        _configure_logging()
        t = time.perf_counter()
        agent, collection = loader()
        app.state.agent = agent
        app.state.chunks = collection.count() if hasattr(collection, "count") else 0
        app.state.games = _count_games()
        app.state.startup_ms = round((time.perf_counter() - t) * 1000, 1)
        app.state.started = time.time()
        log.info("agent ready in %.0f ms: mode=%s chunks=%d games=%d", app.state.startup_ms,
                 agent.mode, app.state.chunks, app.state.games)
        yield

    app = FastAPI(
        title="NBA Scouting & Stats Agent",
        version="0.1.0",
        description="Routes NBA questions to SQL game logs, scouting-report retrieval, or both, "
                    "and returns a cited answer as structured JSON.",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def timing(request: Request, call_next):
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
        request.state.request_id = request_id
        t = time.perf_counter()
        response = await call_next(request)
        ms = round((time.perf_counter() - t) * 1000, 1)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Process-Time-Ms"] = str(ms)
        log.info("%s %s %d %.1fms id=%s", request.method, request.url.path, response.status_code, ms, request_id)
        return response

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        # The graph already degrades to offline mode on model errors, so reaching here is a real bug.
        rid = getattr(request.state, "request_id", None)
        log.exception("unhandled error id=%s", rid)
        return JSONResponse(status_code=500, content=ErrorResponse(
            detail=f"internal error: {type(exc).__name__}", request_id=rid).model_dump(),
            headers={"X-Request-ID": rid or ""})

    @app.get("/health", response_model=HealthResponse)
    def health(request: Request) -> HealthResponse:
        agent = getattr(request.app.state, "agent", None)
        if agent is None:
            raise HTTPException(503, "agent not loaded")
        from nba_agent.agent.llm import MODEL
        from nba_agent.players import get_players

        mode = agent.mode
        return HealthResponse(status="ok", mode=mode, model=MODEL if mode == "claude" else None,
                              players=len(get_players()), games=request.app.state.games,
                              chunks=request.app.state.chunks, startup_ms=request.app.state.startup_ms,
                              uptime_s=round(time.time() - request.app.state.started, 1))

    @app.post("/query", response_model=AgentResponse,
              responses={422: {"description": "Invalid request body"}, 500: {"model": ErrorResponse}})
    def query(body: QueryRequest, request: Request) -> AgentResponse:
        res: AgentResponse = request.app.state.agent.ask(body.question.strip())
        # One structured log line per question: easy to grep, or to load into pandas for latency stats.
        log.info("query %s", json.dumps({
            "id": request.state.request_id, "route": res.route, "mode": res.mode, "players": res.players,
            "latency_ms": res.latency_ms, "timings_ms": res.timings_ms, "citations": len(res.citations),
            "over_target": res.latency_ms > LATENCY_TARGET_MS, "warnings": len(res.warnings)}))
        return res

    return app


app = create_app()


def main(argv: list[str] | None = None) -> None:
    """``nba-serve``: run the API with uvicorn."""
    import argparse
    import os

    import uvicorn

    ap = argparse.ArgumentParser(description="Serve the NBA agent over HTTP")
    ap.add_argument("--host", default=os.getenv("HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.getenv("PORT", "8000")))
    ap.add_argument("--offline", action="store_true", help="keyword router + template answers, no API calls")
    ap.add_argument("--reload", action="store_true", help="restart on code changes (development)")
    args = ap.parse_args(argv)
    if args.offline:
        os.environ["NBA_LLM"] = "offline"
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s %(message)s")
    uvicorn.run("nba_agent.api.app:app", host=args.host, port=args.port, reload=args.reload,
                log_level=os.getenv("LOG_LEVEL", "info").lower())


if __name__ == "__main__":
    main()
