-- SQLite schema for player game logs.
-- Percentages are not stored: compute them from makes/attempts so that
-- season-level numbers are weighted correctly.

CREATE TABLE IF NOT EXISTS players (
    player_id   INTEGER PRIMARY KEY,           -- NBA.com personId
    name        TEXT    NOT NULL,
    slug        TEXT    NOT NULL UNIQUE,       -- matches data/reports/<slug>/
    team        TEXT    NOT NULL,              -- team tricode, 2023-24
    position    TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS player_game_logs (
    player_id   INTEGER NOT NULL REFERENCES players(player_id),
    game_id     TEXT    NOT NULL,              -- NBA.com game id, e.g. 0022300061
    season      TEXT    NOT NULL,              -- e.g. 2023-24
    game_date   TEXT    NOT NULL,              -- ISO date, YYYY-MM-DD
    team        TEXT    NOT NULL,
    opponent    TEXT    NOT NULL,
    is_home     INTEGER NOT NULL CHECK (is_home IN (0, 1)),
    wl          TEXT    CHECK (wl IN ('W', 'L')),
    minutes     REAL    NOT NULL,
    fgm INTEGER NOT NULL, fga INTEGER NOT NULL,
    fg3m INTEGER NOT NULL, fg3a INTEGER NOT NULL,
    ftm INTEGER NOT NULL, fta INTEGER NOT NULL,
    oreb INTEGER NOT NULL, dreb INTEGER NOT NULL, reb INTEGER NOT NULL,
    ast INTEGER NOT NULL, stl INTEGER NOT NULL, blk INTEGER NOT NULL,
    tov INTEGER NOT NULL, pf INTEGER NOT NULL,
    pts INTEGER NOT NULL,
    plus_minus  INTEGER,
    source      TEXT    NOT NULL,              -- 'nba_api' or 'nba_com_mirror'
    PRIMARY KEY (player_id, game_id)
);

CREATE INDEX IF NOT EXISTS idx_logs_player_season ON player_game_logs(player_id, season);
CREATE INDEX IF NOT EXISTS idx_logs_date ON player_game_logs(game_date);
CREATE INDEX IF NOT EXISTS idx_logs_opponent ON player_game_logs(opponent);

DROP VIEW IF EXISTS player_season_averages;
CREATE VIEW player_season_averages AS
SELECT
    p.player_id, p.name, g.season,
    COUNT(*)                                           AS games,
    ROUND(AVG(g.minutes), 1)                           AS mpg,
    ROUND(AVG(g.pts), 1)                               AS ppg,
    ROUND(AVG(g.reb), 1)                               AS rpg,
    ROUND(AVG(g.ast), 1)                               AS apg,
    ROUND(AVG(g.stl), 1)                               AS spg,
    ROUND(AVG(g.blk), 1)                               AS bpg,
    ROUND(AVG(g.tov), 1)                               AS tpg,
    ROUND(1.0 * SUM(g.fgm)  / NULLIF(SUM(g.fga), 0), 3)  AS fg_pct,
    ROUND(1.0 * SUM(g.fg3m) / NULLIF(SUM(g.fg3a), 0), 3) AS fg3_pct,
    ROUND(1.0 * SUM(g.ftm)  / NULLIF(SUM(g.fta), 0), 3)  AS ft_pct,
    ROUND(1.0 * SUM(g.pts) / NULLIF(2 * (SUM(g.fga) + 0.44 * SUM(g.fta)), 0), 3) AS ts_pct,
    SUM(CASE WHEN g.wl = 'W' THEN 1 ELSE 0 END)        AS wins
FROM player_game_logs g
JOIN players p USING (player_id)
GROUP BY p.player_id, g.season;
