"""Tests for bets on part of a game, and for team totals."""

import json
from pathlib import Path

import pytest

from bet_tracker_grading import LEAGUES, find_game, judge, leg_label, parts_of, slim_events
from bet_tracker_history import History
from test_bet_tracker import TODAY, VisualTestDisplayManager, bet, card, espn, make

NAMES = ("BUF", "Buffalo Bills"), ("KC", "Kansas City Chiefs")


def game(away, home, state="post", period=None, status=None, league="nfl"):
    """A game from its points per period."""
    event = espn((*NAMES[0], sum(away)), (*NAMES[1], sum(home)), state=state,
                 status=status or ("STATUS_FINAL" if state == "post" else "STATUS_IN_PROGRESS"))
    match = event["competitions"][0]
    match["status"]["period"] = period or len(away)
    for side, points in zip(match["competitors"], (home, away)):
        side["linescores"] = [{"value": float(n), "period": i} for i, n in enumerate(points, 1)]
    return event


def soccer(goals, state="post", period=2, status="STATUS_FULL_TIME"):
    """goals: (team, seconds)"""
    count = [sum(team == name for team, _ in goals) for name in ("BUF", "KC")]
    event = espn((*NAMES[0], count[0]), (*NAMES[1], count[1]), state=state, status=status)
    match = event["competitions"][0]
    match["status"]["period"] = period
    for side in match["competitors"]:
        side["team"]["id"] = side["team"]["abbreviation"]
    match["details"] = [{"scoringPlay": True, "team": {"id": team}, "clock": {"value": seconds}}
                        for team, seconds in goals] + [{"scoringPlay": False}]
    return event


def grade(event, period, kind, line=None, league="nfl", team="KC"):
    events = slim_events({"events": [event]})
    found, where, _ = find_game(events, league, team)
    return judge({"league": league, "team": team, "period": period, "bet_type": kind,
                  "line": line}, found, where)


# BUF 7 3 0 10 = 20, KC 0 14 7 3 = 24
NFL = (7, 3, 0, 10), (0, 14, 7, 3)


@pytest.mark.parametrize("period, kind, line, expected", [
    ("1h", "over", 23.5, "won"), ("1h", "over", 24, "push"), ("1h", "under", 23.5, "lost"),
    ("2h", "over", 20.5, "lost"), ("2h", "moneyline", None, "push"),
    ("1q", "moneyline", None, "lost"), ("1q", "spread", 7.5, "won"),
    ("2q", "over", 16.5, "won"), ("3q", "under", 7, "push"), ("4q", "spread", 6.5, "lost"),
    ("game", "team_over", 23.5, "won"), ("game", "team_over", 24, "push"),
    ("game", "team_under", 24.5, "won"), ("1h", "team_over", 13.5, "won"),
    ("1h", "team_under", 13.5, "lost"), ("3q", "team_over", 7.5, "lost"),
    ("1h", "team_over", None, "check"), ("p1", "over", 1.5, "check"),
    ("f5", "over", 1.5, "check"),
])
def test_final_results(period, kind, line, expected):
    assert grade(game(*NFL), period, kind, line)[0] == expected


def test_team_totals_count_the_named_team():
    assert grade(game(*NFL), "game", "team_over", 20.5, team="BUF")[0] == "lost"
    assert grade(game(*NFL), "1h", "team_over", 9.5, team="BUF")[0] == "won"


def test_overtime_counts_in_the_second_half_but_not_the_fourth_quarter():
    overtime = game((7, 3, 0, 10, 0), (0, 14, 3, 3, 6))
    assert grade(overtime, "2h", "team_over", 11.5)[0] == "won"
    assert grade(overtime, "4q", "team_over", 3.5)[0] == "lost"
    assert grade(overtime, "game", "team_over", 25.5)[0] == "won"


def test_college_basketball_has_two_halves():
    event = game((41, 34, 5), (39, 36, 8))
    assert grade(event, "1h", "over", 79.5, "ncaam")[0] == "won"
    assert grade(event, "2h", "team_over", 43.5, "ncaam")[0] == "won"
    assert grade(event, "1q", "over", 20, "ncaam")[0] == "check"


def test_hockey_and_baseball():
    assert grade(game((1, 0, 2), (0, 3, 0)), "p2", "team_over", 2.5, "nhl")[0] == "won"
    innings = game((0, 1, 0, 0, 0, 2, 0, 0, 0), (0, 0, 0, 2, 0, 0, 0, 4))
    assert grade(innings, "i1", "under", 0.5, "mlb")[0] == "won"
    assert grade(innings, "f3", "moneyline", None, "mlb")[0] == "lost"
    assert grade(innings, "f5", "spread", -0.5, "mlb")[0] == "won"
    assert grade(innings, "f7", "over", 5.5, "mlb")[0] == "lost"


def test_a_shortened_game_does_not_settle_innings_that_were_not_played():
    short = game((0, 1, 0, 0, 0), (0, 0, 0, 2))
    assert grade(short, "f3", "over", 0.5, "mlb")[0] == "won"
    assert grade(short, "f7", "under", 5.5, "mlb") == ("check", "No period score")


def test_soccer_halves_come_from_the_goal_times():
    event = soccer([("KC", 600), ("BUF", 2700), ("KC", 2751), ("KC", 5400)])
    assert grade(event, "1h", "over", 1.5, "epl")[0] == "won"
    assert grade(event, "1h", "draw", None, "epl")[0] == "won"
    assert grade(event, "1h", "moneyline", None, "epl")[0] == "lost"
    assert grade(event, "2h", "team_over", 1.5, "epl")[0] == "won"
    assert grade(soccer([]), "1h", "under", 0.5, "epl")[0] == "won"


def test_soccer_halves_settle_when_extra_time_was_played():
    event = soccer([("KC", 600), ("BUF", 5000), ("KC", 6000)], period=4, status="STATUS_FINAL_AET")
    assert grade(event, "2h", "over", 1.5, "ucl")[0] == "lost"
    assert grade(event, "game", "over", 1.5, "ucl")[0] == "check"


def test_scores_that_do_not_add_up_are_not_used():
    event = game(*NFL)
    event["competitions"][0]["competitors"][0]["score"] = "25"
    assert grade(event, "1h", "over", 23.5) == ("check", "No period score")
    assert grade(event, "game", "over", 44.5)[0] == "won"


@pytest.mark.parametrize("points, period, status, expected", [
    (((7,), (0,)), 1, None, ("even", "Need 17")),
    (((7, 3), (0, 7)), 2, None, ("even", "Need 7")),
    (((7, 3), (0, 14)), 2, None, ("winning", "Over")),
    (((7, 3), (0, 14)), 2, "STATUS_HALFTIME", ("won", "")),
    (((7, 3, 0), (0, 14, 3)), 3, None, ("won", "")),
    (((7, 3), (0, 7)), 2, "STATUS_END_PERIOD", ("lost", "")),
])
def test_a_first_half_total_during_the_game(points, period, status, expected):
    event = game(*points, state="in", period=period, status=status)
    assert grade(event, "1h", "over", 23.5) == expected


def test_the_second_half_waits_for_the_first():
    for status in (None, "STATUS_HALFTIME"):
        event = game((7, 3), (0, 14), state="in", period=2, status=status)
        assert grade(event, "2h", "over", 0.5) == ("upcoming", "")
    event = game((7, 3, 0), (0, 14, 3), state="in", period=3)
    assert grade(event, "2h", "team_over", 9.5) == ("even", "Need 7")


def test_a_scoreless_start_without_period_scores():
    event = espn((*NAMES[0], 0), (*NAMES[1], 0))
    event["competitions"][0]["status"]["period"] = 1
    assert grade(event, "1q", "over", 3.5) == ("even", "Need 4")


@pytest.mark.parametrize("period, kind, line, label", [
    ("1h", "over", 24.5, "KC 1H O24.5"), ("game", "team_under", 20.5, "KC TT U20.5"),
    ("1q", "moneyline", None, "KC 1Q ML"), ("i1", "under", 0.5, "KC 1INN U0.5"),
    ("2h", "spread", -3, "KC 2H -3"), ("1h", "team_over", 13.5, "KC 1H TT O13.5"),
])
def test_labels(period, kind, line, label):
    assert leg_label({"team": "KC", "period": period, "bet_type": kind, "line": line}) == label


# -- in the plugin ---------------------------------------------------------------------------

def test_the_card_shows_the_score_of_the_period():
    shown = card([bet(period="1h", bet_type="over", line=23.5)], [game(*NFL)])
    assert shown["state"] == "won" and shown["legs"][0]["points"] == "10-14"


def test_a_settled_first_half_is_not_live():
    event = game((7, 3, 0), (0, 14, 3), state="in", period=3)
    plugin = make([bet(period="1h", bet_type="over", line=23.5)], [event])
    plugin.update()
    assert plugin.data["cards"][0]["state"] == "won" and not plugin.has_live_content()
    assert plugin.history.results()[0]["kind"] == "over"


def test_games_stored_by_an_older_version_are_fetched_again():
    plugin = make([bet(period="1h", bet_type="over", line=23.5)], [game(*NFL)])
    plugin.update()
    for day in plugin.days.values():
        for event in day["events"]:
            del event["home"]["periods"], event["away"]["periods"], event["period"]
    plugin.api.get.reset_mock()
    plugin.update()
    assert plugin.api.get.call_count == 1
    assert plugin.data["cards"][0]["state"] == "won"
    plugin.update()
    assert plugin.api.get.call_count == 1


def test_missing_period_scores_do_not_reopen_a_settled_bet():
    row = bet(period="1h", bet_type="over", line=23.5)
    plugin = make([row], [game((7, 3, 0), (0, 14, 3), state="in", period=3)])
    plugin.update()
    late = game((7, 3, 0), (0, 14, 3), state="in", period=3)
    late["competitions"][0]["competitors"][0]["score"] = "20"
    plugin.days["nfl", TODAY]["fetched"] = 0
    plugin.api.get.return_value = {"events": [late]}
    plugin.update()
    assert plugin.data["cards"][0]["state"] == "won"
    assert not plugin.history.replaced


def saved(plugin, *rows):
    plugin.on_config_change({"enabled": True, "bets": list(rows)})
    plugin.update()
    return plugin.history.results()


def test_first_half_deleted_and_second_half_added_in_one_save():
    first = bet(period="1h", bet_type="over", line=23.5)
    plugin = make([first], [game(*NFL)])
    plugin.update()
    assert len(saved(plugin, bet(period="2h", bet_type="over", line=20.5))) == 2


def test_correcting_only_the_period_is_an_edit():
    plugin = make([bet(period="1h", bet_type="over", line=23.5)], [game(*NFL)])
    plugin.update()
    assert [r["state"] for r in saved(plugin, bet(period="2h", bet_type="over", line=23.5))] == [
        "lost"]


def test_bets_saved_before_1_5_are_still_recognised(tmp_path):
    path = tmp_path / "history.json"
    plugin = make([bet()], [game(*NFL)])
    plugin.history = History(path, plugin.logger)
    plugin.update()
    data = json.loads(path.read_text())
    for part in ("legs", "rows"):
        del data["bets"][0][part][0]["period"]
    path.write_text(json.dumps(data))
    plugin = make([bet()], [game(*NFL)])
    plugin.history = History(path, plugin.logger)
    plugin.update()
    assert len(plugin.history.bets) == 1 and not plugin.history.replaced


def test_the_form_offers_the_periods_the_rules_know():
    schema = json.loads((Path(__file__).parent / "config_schema.json").read_text(encoding="utf-8"))
    fields = schema["properties"]
    offered = fields["bets_table"]["x-widget-config"]["periods"]
    assert offered == {league: list(parts_of(league)) for league in LEAGUES}
    known = {part for parts in offered.values() for part in parts} | {"game"}
    assert set(fields["bets"]["items"]["properties"]["period"]["enum"]) == known


@pytest.mark.parametrize("away, home, expected", [
    ((7, 3, 0), (0, 14, 3), ("WON", "")), ((7, 3), (0, 7), ("", "Need 7")),
])
def test_the_status_row_on_a_square_panel_without_logos(away, home, expected):
    event = game(away, home, state="in", period=len(away))
    plugin = make([bet(period="1h", bet_type="over", line=23.5)], [event], show_logos=False,
                  show_summary=False)
    plugin.display_manager = VisualTestDisplayManager(64, 64)
    plugin.update()
    rows = []
    plugin._pair = lambda region, left, right, *colors: rows.append((left, right))
    plugin._draw_card(plugin.data["cards"][0], 0)
    assert rows[2] == expected


def test_a_long_team_total_keeps_its_line_on_a_narrow_panel():
    plugin = make([], [])
    drawn = []
    plugin.draw_fit = lambda text, *args, **kw: drawn.append(text)
    box = plugin.layout.bounds
    for width in (64, 60, 56):
        plugin._pair(box.left_col(width), "LAL 2H TT U110.5", "", (1, 1, 1), (1, 1, 1))
    assert drawn == ["LAL 2H TT U110.5", "LAL 2H TTU110.5", "LAL 2H TU110.5"]
