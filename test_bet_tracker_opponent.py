"""Tests for game totals entered with both teams. No network, and only invented bets."""

import json
from pathlib import Path

import pytest

from bet_tracker_grading import find_game, slim_events
from bet_tracker_history import History
from test_bet_tracker import bet, card, espn, final, make

NY_LA = [espn(("LAL", "Los Angeles Lakers", 90), ("NY", "New York Knicks", 99)),
         espn(("LAC", "Los Angeles Clippers", 80), ("BKN", "Brooklyn Nets", 70))]


def total(**kw):
    return bet(**{"bet_type": "over", "line": 34.5, "opponent": "BUF", **kw})


def find(events, *args):
    return find_game(slim_events({"events": events}), *args)


@pytest.mark.parametrize("teams", [("KC", "BUF"), ("BUF", "KC"), ("Chiefs", "buffalo"),
                                   ("KC", ""), ("", "KC")])
@pytest.mark.parametrize("kind, state", [("over", "won"), ("under", "lost")])
def test_a_total_takes_both_teams_in_any_order_or_one(teams, kind, state):
    first = card([total(team=teams[0], opponent=teams[1], bet_type=kind)], [final()])
    assert first["state"] == state


def test_teams_that_do_not_meet_are_pointed_out():
    events = [final(), espn(("PHI", "Philadelphia Eagles", 0), ("DAL", "Dallas Cowboys", 0))]
    assert card([total(opponent="DAL")], events)["note"] == "Check the teams"
    assert card([total(opponent="Bufalo")], events)["note"] == "Check the teams"
    assert card([total(team="SF", opponent="SEA")], events)["note"] == "Game not found"


def test_the_other_team_settles_a_name_two_teams_share():
    assert find(NY_LA, "nba", "Los Angeles")[2] == "Which team?"
    assert find(NY_LA, "nba", "Los Angeles", 1, "Brooklyn")[0]["away"]["abbr"] == "LAC"
    assert find(NY_LA, "nba", "NYK", 1, "Los Angeles")[0]["away"]["abbr"] == "LAL"


def test_one_shared_name_typed_twice_is_one_game():
    derby = [espn(("LAL", "Los Angeles Lakers", 90), ("LAC", "Los Angeles Clippers", 99))]
    assert find(derby, "nba", "Los Angeles", 1, "Los Angeles")[0]
    assert find(derby, "nba", "Los Angeles", 2, "Los Angeles")[2] == "Game not found"


def test_doubleheader_with_both_teams():
    events = [espn(start="2026-06-01T23:00Z", detail="late"),
              espn(start="2026-06-01T17:00Z", detail="early")]
    assert find(events, "mlb", "KC", 1, "BUF")[0]["detail"] == "early"
    assert find(events, "mlb", "KC", 2, "BUF")[0]["detail"] == "late"


@pytest.mark.parametrize("kind, line", [("moneyline", None), ("spread", -3.5), ("team_over", 20.5)])
def test_a_hidden_other_team_is_ignored(kind, line):
    assert card([total(opponent="DAL", bet_type=kind, line=line)], [final()])["state"] == "won"


def test_adding_the_other_team_to_a_settled_bet_keeps_it_one_bet(tmp_path):
    path = tmp_path / "history.json"

    def start():
        plugin = make([total(opponent="")], [final()])
        plugin.history = History(path, plugin.logger)
        plugin.update()
        return plugin

    start()
    saved = json.loads(path.read_text(encoding="utf-8"))
    for row in saved["bets"][0]["legs"] + saved["bets"][0]["rows"]:
        del row["opponent"]  # as a version before 1.7 saved it
    path.write_text(json.dumps(saved), encoding="utf-8")
    plugin = start()
    assert len(plugin.history.bets) == 1 and not plugin.history.replaced
    plugin.on_config_change({**plugin.config, "bets": [total()]})
    assert len(plugin.history.bets) == 1
    assert plugin.history.bets[0]["result"]["state"] == "won"
    assert plugin.history.bets[0]["rows"][0]["opponent"] == "BUF"


def test_the_table_asks_for_it_after_the_bet():
    bets = json.loads(Path(__file__).with_name("config_schema.json").read_text(
        encoding="utf-8"))["properties"]["bets"]
    columns = bets["x-columns"]
    at = columns.index("bet_type")
    assert columns[at:at + 3] == ["bet_type", "team", "opponent"]
    assert bets["items"]["properties"]["opponent"]["default"] == ""
