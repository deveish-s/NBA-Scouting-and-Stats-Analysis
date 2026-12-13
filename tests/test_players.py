from nba_agent.players import get_players, slugify


def test_roster_has_20_unique_players():
    roster = get_players()
    assert len(roster) == 20
    assert len({p.player_id for p in roster}) == 20


def test_slugify():
    assert slugify("De'Aaron Fox") == "deaaron-fox"
    assert slugify("Nikola Jokić") == "nikola-jokic"
