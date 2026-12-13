from nba_agent.data.ingest import normalize_game_id, parse_matchup, parse_minutes


def test_parse_minutes():
    assert parse_minutes("34:30") == 34.5
    assert parse_minutes("") == 0.0
    assert parse_minutes(36) == 36.0


def test_parse_matchup():
    assert parse_matchup("BOS vs. NYK") == ("BOS", "NYK", 1)
    assert parse_matchup("DEN @ LAL") == ("DEN", "LAL", 0)


def test_normalize_game_id():
    assert normalize_game_id(22300061) == "0022300061"
