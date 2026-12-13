# NBA Scouting & Stats Analysis Agent: Demo

An agent that answers basketball questions by combining SQL over 2,586 NBA game logs with retrieval
over 60 scouting reports (383 chunks in ChromaDB), served as a Dockerized FastAPI API that returns
cited, structured JSON. Code, architecture and setup: [project README](../README.md).

Captured from the Docker container running locally (Claude mode), queried through the Swagger UI at
`http://localhost:8000/docs`.

**A live query, end to end.** "How many blocks did Wemby have in 2023-24?" The agent resolves the
nickname to `victor-wembanyama`, routes to `sql`, writes and runs the query, and answers with a
citation to the game logs (254 blocks, 3.6 per game, 71 games) in about 4 s.

![Live query in Swagger: Wembanyama blocks](media/demo-wemby-blocks.gif)

**Scouting-report retrieval.** "How do defenses try to slow down Stephen Curry when he doesn't have
the ball?" has no number to look up, so the agent routes to `rag`: it pulls chunks from Curry's
defense and offense reports in ChromaDB and writes a game-plan answer where every claim carries a
report citation (`[R1]`, `[R2]`, `[R4]`, `[R5]`) pointing to the exact file and chunk id.

![Curry off-ball defense question routed to rag, with report citations](media/demo-curry-off-ball-defense.gif)

**Judgement questions use both sources.** "Is fouling Giannis a good strategy given his free throw
shooting?" routes to `both`. The agent pulls his free-throw numbers from the game logs (65.7% on
10.7 attempts per game in 2023-24, `[S1]`, with the SQL shown) and weighs them against his scouting
reports (`[R1]`..`[R3]`). It then works out the trade-off itself (about 1.3 points per trip) and says
what the sources can't settle, rather than overclaiming.

![Fouling Giannis question routed to both, with SQL and report citations](media/demo-giannis-fouling.gif)

**SQL + scouting reports in one answer.** "Why did Tatum's scoring drop in 2023-24?" routes to `both`:
the numbers come from the game logs `[S1]` and the context from season-review report chunks (`[R1]`, `[R4]`, `[R5]`),
each citation carrying its source file and chunk id. The agent also says what the sources *can't*
explain instead of guessing.

![Tatum question routed to both, with SQL and report citations](media/query-both-tatum.png)

**Transparent SQL.** "What was LeBron's scoring average against the Suns in 2023-24?" routes to `sql`.
The exact query the model wrote is returned in the response, so every number can be checked
(24.4 ppg over 5 games vs PHX).

![LeBron vs Suns routed to sql, with the generated query](media/query-sql-lebron-suns.png)

**It really runs in Docker.** `docker compose up --build` builds the image and the API starts with the index
and database loaded (`chunks=383 games=2586`). Each `POST /query` logs one structured line with the
route, players, per-node timings and citation count.

![Docker compose startup and structured query log](media/docker-startup-logs.png)
