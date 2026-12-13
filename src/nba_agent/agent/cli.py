"""Ask the agent a question from the terminal and print the JSON response.

    nba-ask "How does SGA generate steals?"
    nba-ask --offline "Which player played 79 games in back-to-back seasons?"
"""
from __future__ import annotations

import argparse
import os


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("question")
    ap.add_argument("--offline", action="store_true", help="keyword router + template answers, no API calls")
    args = ap.parse_args(argv)
    if args.offline:
        os.environ["NBA_LLM"] = "offline"

    from nba_agent.agent.graph import Agent  # import after NBA_LLM is set

    print(Agent().ask(args.question).model_dump_json(indent=2))


if __name__ == "__main__":
    main()
