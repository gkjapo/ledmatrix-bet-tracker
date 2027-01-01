"""Tests for Bet Tracker. No network: the API client is replaced.

    PYTHONPATH=/path/to/LEDMatrix python -m pytest test_bet_tracker.py
"""

import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest

PLUGIN_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(PLUGIN_DIR))

from bet_tracker_grading import (  # noqa: E402
    ALIASES, combine, find_game, judge, profit, slim_events, win_amount,
)
from manager import BetTrackerPlugin  # noqa: E402
from src.plugin_system.testing import (  # noqa: E402
    MockCacheManager, MockPluginManager, VisualTestDisplayManager,
)

TODAY = datetime.now(timezone.utc).date().isoformat()


def espn(away=("BUF", "Buffalo Bills", 14), home=("KC", "Kansas City Chiefs", 21), state="in",
         status="STATUS_IN_PROGRESS", detail="4:12 - 3rd", start=None, completed=None):
    def side(where, team):
        return {"homeAway": where, "score": str(team[2]),
                "team": {"abbreviation": team[0], "displayName": team[1],
                         "location": team[1].rsplit(" ", 1)[0], "name": team[1].rsplit(" ", 1)[-1]}}
    kind = {"name": status, "state": state, "shortDetail": detail,
            "completed": state == "post" if completed is None else completed}
    start = start or (datetime.now(timezone.utc) - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%MZ")
    return {"id": away[0], "date": start, "competitions": [
        {"competitors": [side("home", home), side("away", away)], "status": {"type": kind}}]}


def final(away=14, home=21, **kw):
    return espn(("BUF", "Buffalo Bills", away), ("KC", "Kansas City Chiefs", home),
                state="post", status=kw.pop("status", "STATUS_FINAL"), detail="Final", **kw)


def bet(**kw):
    return {"league": "nfl", "game_date": TODAY, "team": "KC", "bet_type": "moneyline",
            "line": None, "odds": -110, "stake": 20, **kw}


def make(bets, events, **config):
    plugin = BetTrackerPlugin("bet-tracker", {"enabled": True, "bets": bets, **config},
                              VisualTestDisplayManager(128, 32), MockCacheManager(),
                              MockPluginManager())
    plugin.api = MagicMock()
    plugin.api.get.return_value = {"events": events}
    return plugin


def card(bets, events, **config):
    plugin = make(bets, events, **config)
    plugin.update()
    return plugin.data["cards"][0]


def state_of(kind, line, away, home, over=True, league="nfl", status="STATUS_FINAL", team="KC"):
    event = final(away, home, status=status) if over else espn(
        ("BUF", "Buffalo Bills", away), ("KC", "Kansas City Chiefs", home))
    events = slim_events({"events": [event]})
    found, where, _ = find_game(events, league, team)
    return judge({"league": league, "team": team, "bet_type": kind, "line": line}, found, where)[0]


@pytest.mark.parametrize("args, expected", [
    (("moneyline", None, 14, 21), "won"), (("moneyline", None, 21, 14), "lost"),
    (("moneyline", None, 20, 20), "push"),
    (("spread", -7, 14, 21), "push"), (("spread", -6.5, 14, 21), "won"),
    (("spread", -7.5, 14, 21), "lost"), (("spread", 3.5, 23, 20), "won"), (("spread", 0, 14, 21), "won"),
    (("over", 34.5, 14, 21), "won"), (("over", 35, 14, 21), "push"), (("over", 35.5, 14, 21), "lost"),
    (("under", 35.5, 14, 21), "won"), (("under", 34.5, 14, 21), "lost"),
    (("spread", None, 14, 21), "check"), (("draw", None, 1, 1), "check"),
])
def test_final_results(args, expected):
    assert state_of(*args) == expected


def test_away_team_spread():
    assert state_of("spread", 7.5, 14, 21, team="BUF") == "won"
    assert state_of("spread", 6.5, 14, 21, team="Bills") == "lost"


def test_soccer_rules():
    assert state_of("moneyline", None, 1, 1, league="epl") == "lost"
    assert state_of("draw", None, 1, 1, league="epl") == "won"
    assert state_of("moneyline", None, 1, 2, league="ucl", status="STATUS_FINAL_AET") == "check"


@pytest.mark.parametrize("args, expected", [
    (("spread", -3.5, 14, 21), "winning"), (("spread", -7.5, 14, 21), "losing"),
    (("spread", -7, 14, 21), "even"), (("over", 47.5, 14, 21), "even"),
    (("over", 30.5, 14, 21), "winning"), (("under", 47.5, 14, 21), "winning"),
    (("under", 30.5, 14, 21), "losing"),
])
def test_live_state_is_never_settled(args, expected):
    assert state_of(*args, over=False) == expected


def test_points_still_needed():
    leg = {"league": "nfl", "team": "KC", "bet_type": "over", "line": 47.5}
    event = slim_events({"events": [espn()]})[0]
    assert judge(leg, event, "home")[1] == "Need 13"          # 35 + 13 = 48
    assert judge({**leg, "line": 47}, event, "home")[1] == "Need 13"  # 47 only pushes


def test_odds():
    assert win_amount(20, -110) == 18.18
    assert win_amount(20, 150) == 30
    assert win_amount(20, 50) is None and win_amount(20, None) is None


def test_profit_of_bonus_bets_and_payouts():
    assert profit("lost", 20, -110, False, None) == -20
    assert profit("lost", 20, -110, True, None) == 0
    assert profit("won", 20, 150, True, None) == 30
    assert profit("winning", 20, 150, False, 26.5) == 6.5   # cashed out
    assert profit("winning", 20, 150, False, 0) == -20


def test_parlay_states():
    assert combine(["won", "won"]) == "won"
    assert combine(["won", "lost", "upcoming"]) == "lost"
    assert combine(["won", "push"]) == "check"      # the book lowers the odds
    assert combine(["push", "push"]) == "push"
    assert combine(["won", "upcoming"]) == "winning"
    assert combine(["winning", "losing"]) == "losing"


@pytest.mark.parametrize("typed", ["KC", "kc", "Chiefs", "Kansas City", "Kansas City Chiefs"])
def test_team_spellings(typed):
    assert find_game(slim_events({"events": [espn()]}), "nfl", typed)[1] == "home"


def test_ambiguous_and_missing_teams_are_not_guessed():
    events = slim_events({"events": [
        espn(("NYG", "New York Giants", 0), ("DAL", "Dallas Cowboys", 0)),
        espn(("NYJ", "New York Jets", 0), ("MIA", "Miami Dolphins", 0))]})
    assert find_game(events, "nfl", "New York")[2] == "Which team?"
    assert find_game(events, "nfl", "Bears")[2] == "Game not found"


def test_sportsbook_abbreviation():
    events = slim_events({"events": [espn(("WSH", "Washington Commanders", 0))]})
    assert find_game(events, "nfl", "WAS")[1] == "away"


def test_doubleheader():
    events = slim_events({"events": [
        espn(start="2026-06-01T23:00Z", detail="late"), espn(start="2026-06-01T17:00Z", detail="early")]})
    assert find_game(events, "mlb", "KC", 1)[0]["detail"] == "early"
    assert find_game(events, "mlb", "KC", 2)[0]["detail"] == "late"


def test_postponed_needs_a_person():
    postponed = espn(state="post", status="STATUS_POSTPONED", detail="Postponed", completed=False)
    assert card([bet()], [postponed])["state"] == "check"
    settled = card([bet(result="push")], [postponed])
    assert settled["state"] == "push" and settled["profit"] == 0


def test_parlay_rows_become_one_bet_with_the_stake_once():
    rows = [bet(parlay="A", odds=264, stake=10), bet(parlay="a ", bet_type="over", line=30.5,
                                                    odds=None, stake=None)]
    plugin = make(rows, [final()])
    plugin.update()
    first, summary = plugin.data["cards"]
    assert len(first["legs"]) == 2 and first["state"] == "won" and first["profit"] == 26.4
    assert summary["total"] == 26.4 and summary["record"] == [1, 0, 0]


def test_summary_counts_old_bets_that_have_no_card():
    old = (datetime.now(timezone.utc).date() - timedelta(days=30)).isoformat()
    plugin = make([bet(game_date=old, result="lost"), bet()], [espn()])
    plugin.update()
    assert len(plugin.data["cards"]) == 2
    summary = plugin.data["cards"][-1]
    assert summary["total"] == -20 and summary["at_risk"] == 20 and summary["open_bets"] == 1


def test_bad_odds_and_missing_date_are_pointed_out():
    assert card([bet(odds=None)], [final()])["note"] == "Check the odds"
    assert card([bet(game_date="")], [])["note"] == "Add the date"


def test_junk_rows_do_not_break_it():
    rows = [None, {}, bet(team=""), bet(league="cricket"), bet(odds="abc", stake=""),
            bet(line=float("nan"), bet_type="spread")]
    plugin = make(rows, [espn(), {"junk": 1}])
    plugin.update()
    assert plugin.display(force_clear=True) is True


def test_display_never_fetches():
    plugin = make([bet()], [espn()])
    plugin.update()
    plugin.api.get.reset_mock()
    plugin.display(force_clear=True)
    plugin.api.get.assert_not_called()


def test_no_bets_skips_the_screen():
    plugin = make([], [])
    plugin.update()
    assert plugin.display() is False
    plugin.api.get.assert_not_called()


def test_one_request_for_two_bets_on_the_same_day():
    plugin = make([bet(), bet(team="BUF")], [espn()])
    plugin.update()
    assert plugin.api.get.call_count == 1


def test_polling_pace(monkeypatch):
    live = make([bet()], [espn()])
    live.update()
    assert 50 <= live.get_update_interval() <= 60
    live.update()
    assert live.api.get.call_count == 1  # not due yet

    done = make([bet()], [final()])
    done.update()
    assert done.get_update_interval() == 3600
    later = time.time() + 99999
    monkeypatch.setattr(time, "time", lambda: later)
    done.update()
    assert done.api.get.call_count == 1  # a final score is not asked for again


def test_failed_fetch_keeps_the_last_score(monkeypatch):
    plugin = make([bet()], [espn()])
    plugin.update()
    plugin.api.get.return_value = None
    later = time.time() + 61
    monkeypatch.setattr(time, "time", lambda: later)
    plugin.update()
    assert plugin.api.get.call_count == 2
    assert plugin.data["cards"][0]["legs"][0]["score"] == "BUF 14 KC 21"


def test_saved_settings_apply_without_a_restart():
    plugin = make([bet()], [espn()])
    plugin.update()
    plugin.on_config_change({"enabled": True, "bets": [bet(team="BUF")]})
    assert plugin.data["cards"][0]["legs"][0]["label"] == "BUF ML"
    plugin.on_config_change({"enabled": True, "bets": []})
    assert plugin.display() is False


def test_hidden_amounts_never_reach_the_panel():
    plugin = make([bet(), bet(result="won")], [espn()], hide_amounts=True)
    plugin.update()
    drawn = []
    plugin.draw_fit = lambda text, *a, **k: drawn.append(text)
    for item in plugin.data["cards"]:
        plugin._draw_card(item, 0)
    assert drawn and not any("$" in text for text in drawn)


def test_every_card_gets_its_turn(monkeypatch):
    plugin = make([bet(), bet(team="BUF")], [espn()])
    plugin.update()
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    seen = []
    plugin.display(force_clear=True)
    for _ in range(int(plugin.get_display_duration())):
        seen.append(plugin._index)
        clock[0] += 1
        plugin.display()
    assert set(seen) == {0, 1, 2}


def test_each_screen_has_its_own_time():
    start = (datetime.now(timezone.utc) + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%MZ")
    events = [espn(), espn(("DAL", "Dallas Cowboys", 0), ("NYG", "New York Giants", 0),
                           state="pre", status="STATUS_SCHEDULED", start=start)]
    bets = [bet(), bet(team="DAL"), bet(result="won"), bet(team="ZZZ")]
    times = {"live_seconds": 30, "upcoming_seconds": 8, "settled_seconds": 4,
             "summary_seconds": 10, "breakdown_seconds": 12}
    plugin = make(bets, events, show_league_breakdown=True, max_duration=600, **times)
    plugin.update()
    cards = plugin.data["cards"]
    assert {plugin._screen(c): plugin._seconds(c) for c in cards} == {
        "live": 30, "upcoming": 8, "settled": 4, "summary": 10, "breakdown": 12, None: 6}
    assert plugin.get_display_duration() == sum(plugin._seconds(c) for c in cards)

    plugin.on_config_change({"enabled": True, "bets": bets, "seconds_per_bet": 7,
                             "live_seconds": None, "summary_seconds": 10})
    assert {plugin._screen(c): plugin._seconds(c) for c in plugin.data["cards"]} == {
        "live": 7, "upcoming": 7, "settled": 7, "summary": 10, None: 7}


def test_a_parlay_keeps_time_for_every_leg():
    legs = [bet(parlay="A"), bet(parlay="A", team="BUF", stake=None, odds=None),
            bet(parlay="A", bet_type="over", line=40, stake=None, odds=None)]
    plugin = make(legs, [espn()], live_seconds=2)
    plugin.update()
    assert plugin._seconds(plugin.data["cards"][0]) == 9


@pytest.mark.parametrize("shown, expected", [(3, 1), (20, 2)])
def test_a_card_cut_short_comes_back(monkeypatch, shown, expected):
    plugin = make([bet(), bet(team="BUF"), bet()], [espn()], live_seconds=30, max_duration=40)
    plugin.update()
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    plugin.display(force_clear=True)
    clock[0] += 30
    plugin.display()
    assert plugin._index == 1
    clock[0] += shown
    plugin.display()
    clock[0] += 300  # other plugins' turns
    plugin.display(force_clear=True)
    assert plugin._index == expected


def test_a_card_longer_than_the_turn_does_not_get_stuck(monkeypatch):
    plugin = make([bet(), bet(team="BUF")], [espn()], live_seconds=60, max_duration=10)
    plugin.update()
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    plugin.display(force_clear=True)
    clock[0] += 9
    plugin.display()
    clock[0] += 300
    plugin.display(force_clear=True)
    assert plugin._index == 1


def test_live_content():
    live, done = make([bet()], [espn()]), make([bet()], [final()])
    live.update(), done.update()
    assert live.has_live_content() and not done.has_live_content()


def test_schema_defaults_match_the_code():
    props = json.loads((PLUGIN_DIR / "config_schema.json").read_text(encoding="utf-8"))
    assert set(props["x-propertyOrder"]) == set(props["properties"])
    plugin = make([], [])
    for name in ("hide_amounts", "show_summary", "settled_days", "seconds_per_bet", "max_duration",
                 "live_update_interval", "update_interval"):
        assert getattr(plugin, name) == props["properties"][name]["default"], name


@pytest.mark.parametrize("espn_abbr", ["UTA", "UTAH"])
@pytest.mark.parametrize("typed", ["UTA", "utah", "Mammoth"])
def test_utah_is_found_whichever_way_espn_spells_it(espn_abbr, typed):
    game = espn((espn_abbr, "Utah Mammoth", 2), ("VAN", "Vancouver Canucks", 1))
    events = slim_events({"events": [game]})
    found, where, _ = find_game(events, "nhl", typed)
    assert found and where == "away"


@pytest.mark.parametrize("league", ALIASES)
def test_every_other_spelling_still_works_and_so_does_the_spelling_itself(league):
    for typed, abbr in ALIASES[league].items():
        for name in (typed, abbr):
            game = espn((name, "Some Team", 2), ("ZZZ", "Other Side", 1))
            events = slim_events({"events": [game]})
            assert find_game(events, league, typed)[1] == "away"
