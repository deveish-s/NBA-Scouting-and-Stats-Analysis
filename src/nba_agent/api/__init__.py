"""HTTP service for the agent. Run with ``nba-serve`` or ``uvicorn nba_agent.api.app:app``."""
from nba_agent.api.app import create_app

__all__ = ["create_app"]
