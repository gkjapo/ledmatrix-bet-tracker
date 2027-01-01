"""Tests for the API. The last ones run it as the LEDMatrix web server does."""

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import pytest

import src
from bet_tracker_api import Refused, handle
from bet_tracker_history import PERIODS, History
from test_bet_tracker import make

HERE = Path(__file__).resolve().parent
SCHEMA = json.loads((HERE / "config_schema.json").read_text(encoding="utf-8"))


def bet(**changes):
    return {"ref": "a", "league": "nfl", "game_date": "2027-01-10", "team": "KC",
            "bet_type": "spread", "line": -3.5, "odds": -110, "stake": 20, **changes}


def add(*bets, rows=()):
    return handle({"do": "add", "bets": list(bets)}, list(rows), SCHEMA)


def test_an_added_bet_is_a_complete_row_on_top():
    old = {"team": "BUF"}
    answer, rows = add(bet(), rows=[old])
    assert answer == {"added": ["a"], "existing": []}
    assert rows[1] is old and set(rows[0]) == set(
        SCHEMA["properties"]["bets"]["items"]["properties"])
    assert rows[0]["result"] == "auto" and rows[0]["payout"] is None


def test_the_plugin_reads_it_like_a_typed_bet():
    rows = add(bet())[1]
    [[leg]] = make(rows, []).tickets
    assert (leg["team"], leg["line"], leg["stake"], leg["day"]) == ("KC", -3.5, 20, "2027-01-10")


def test_repeating_a_call_changes_nothing():
    rows = add(bet())[1]
    assert add(bet(stake=99), rows=rows) == ({"added": [], "existing": ["a"]}, rows)
    parlay = [bet(ref="x", parlay="P"), bet(ref="y", parlay="P", stake=None, odds=None)]
    rows = add(*parlay)[1]
    assert add(*parlay, rows=rows)[1] == rows


def test_a_bet_without_a_ref_gets_one():
    one, two = bet(), bet()
    del one["ref"], two["ref"]
    answer, rows = add(one, two)
    assert len(set(answer["added"])) == 2 and [row["ref"] for row in rows] == answer["added"]


@pytest.mark.parametrize("changes, words", [
    ({"line": None}, "line: is needed"), ({"league": "xfl"}, "bets[0].league"),
    ({"team": "  "}, "team"), ({"team": 5}, "team"), ({"game_date": "01/10/2027"}, "game_date"),
    ({"game_date": "2027-02-30"}, "game_date"), ({"game_date": "20270110"}, "game_date"),
    ({"odds": 1.91}, "odds"), ({"odds": 50}, "American"), ({"stake": -1}, "stake"),
    ({"stake": "20"}, "stake"), ({"period": "p1"}, "period"), ({"teem": "KC"}, "teem"),
    ({"opponent": "BUF"}, "opponent"), ({"bet_type": "draw"}, "soccer"),
    ({"league": "ncaam", "bet_type": "draw"}, "soccer"), ({"ref": "x" * 65}, "ref")])
def test_mistakes_are_named_and_nothing_is_added(changes, words):
    with pytest.raises(Refused, match=words.replace("[", r"\[").replace("]", r"\]")):
        add(bet(**changes))


@pytest.mark.parametrize("request_", [
    [], "add", {}, {"do": "drop"}, {"do": []}, {"do": "add"}, {"do": "add", "bets": []},
    {"do": "add", "bets": ["KC"]}, {"do": "add", "bets": [bet(), bet()]},
    {"do": "add", "bet": bet()}, {"do": "list", "x": 1}, {"do": "remove"},
    {"do": "remove", "refs": "a"}, {"do": "remove", "refs": [""]}, {"do": "remove", "refs": [1]}])
def test_odd_requests_are_refused(request_):
    with pytest.raises(Refused):
        handle(request_, [], SCHEMA)


def test_every_league_bet_and_period_can_be_added():
    fields = SCHEMA["properties"]["bets"]["items"]["properties"]
    periods = SCHEMA["properties"]["bets_table"]["x-widget-config"]["periods"]
    for league in fields["league"]["enum"]:
        for period in ("game", *periods[league]):
            add(bet(league=league, period=period))
    for kind in fields["bet_type"]["enum"]:
        add(bet(league="epl", bet_type=kind))


def test_a_parlay_needs_a_new_name_and_one_stake():
    legs = [bet(ref="x", parlay="Sunday"), bet(ref="y", parlay="sunday ", stake=None, odds=None)]
    rows = add(*legs)[1]
    assert len(make(rows, []).tickets) == 1
    with pytest.raises(Refused, match="already in the table"):
        add(bet(ref="z", parlay="SUNDAY"), rows=rows)
    with pytest.raises(Refused, match="stake on one leg"):
        add(legs[0], {**legs[1], "stake": 20})


def test_a_full_table():
    rows = [{"team": "KC"}] * 199
    assert len(add(bet(), rows=rows)[1]) == 200
    with pytest.raises(Refused, match="200"):
        add(bet(), bet(ref="b"), rows=rows)


def test_remove_only_touches_the_refs_it_is_given():
    rows = [{"team": "BUF"}, {"team": "KC", "ref": ""}, *add(bet())[1], "odd"]
    answer, after = handle({"do": "remove", "refs": ["a", "b", "a"]}, rows, SCHEMA)
    assert answer == {"removed": ["a"], "not_found": ["b"]}
    assert after == [rows[0], rows[1], "odd"]


def test_the_ref_does_not_make_it_another_bet_in_the_history():
    row = add(bet())[1][0]
    assert make([row], []).tickets == make([{**row, "ref": ""}], []).tickets


# -- as the web server runs it ---------------------------------------------------------

CORE = Path(src.__path__[0]).resolve().parent


@pytest.fixture
def root(tmp_path):
    (tmp_path / "config").mkdir()
    save(tmp_path, {"bet-tracker": {"enabled": True, "bets": []}, "other": {"key": "kept"}})
    (tmp_path / "config/config.template.json").write_text("{}", encoding="utf-8")
    return tmp_path


def save(root, config):
    (root / "config/config.json").write_text(json.dumps(config), encoding="utf-8")


def saved(root):
    return json.loads((root / "config/config.json").read_text(encoding="utf-8"))


def call(root, request):
    text = request if isinstance(request, str) else json.dumps(request)
    done = subprocess.run(
        [sys.executable, str(HERE / "bet_tracker_api.py")], input=text, text=True, timeout=60,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        env={**os.environ, "LEDMATRIX_ROOT": str(root), "PYTHONPATH": str(CORE)})
    return done.returncode, json.loads(done.stdout)  # so nothing else may be printed


def test_a_call_saves_to_the_settings(root):
    assert call(root, {"do": "add", "bets": [bet(team="Montréal")]}) == (
        0, {"status": "success", "added": ["a"], "existing": []})
    config = saved(root)
    assert config["bet-tracker"]["bets"][0]["team"] == "Montréal"
    assert config["bet-tracker"]["enabled"] and config["other"] == {"key": "kept"}
    assert call(root, {"do": "list"})[1]["bets"] == config["bet-tracker"]["bets"]
    assert call(root, {"do": "remove", "refs": ["a"]})[1]["removed"] == ["a"]
    assert saved(root)["bet-tracker"]["bets"] == []


def test_secrets_do_not_end_up_in_the_settings_file(root):
    (root / "config/config_secrets.json").write_text('{"other": {"token": "hush"}}')
    assert call(root, {"do": "add", "bets": [bet()]})[0] == 0
    assert "hush" not in (root / "config/config.json").read_text(encoding="utf-8")


@pytest.mark.parametrize("request_", ["", "{", '{"do": "add", "bets": [{"line": NaN}]}',
                                      {"do": "add", "bets": [bet(line=None)]}])
def test_a_refused_call_changes_nothing(root, request_):
    before = (root / "config/config.json").read_bytes()
    code, answer = call(root, request_)
    assert code == 1 and answer["status"] == "error" and answer["message"]
    assert (root / "config/config.json").read_bytes() == before


def test_a_plugin_that_was_never_saved_and_a_damaged_file(root):
    save(root, {})
    assert "save it once" in call(root, {"do": "list"})[1]["message"]
    (root / "config/config.json").write_text("{broken")
    code, answer = call(root, {"do": "add", "bets": [bet()]})
    assert code == 1 and answer["message"].startswith("Bet Tracker failed")
    assert (root / "config/config.json").read_text() == "{broken"


@pytest.mark.skipif(sys.platform == "win32", reason="the lock is for Linux, where panels run")
def test_calls_at_the_same_moment_all_count(root):
    with ThreadPoolExecutor(6) as pool:
        codes = list(pool.map(lambda n: call(root, {"do": "add", "bets": [bet(ref=str(n))]})[0],
                              range(6)))
    assert codes == [0] * 6 and len(saved(root)["bet-tracker"]["bets"]) == 6


# -- results ---------------------------------------------------------------------------


def followed(root, rows, **config):
    """A plugin that has followed these bets and saved its history where the API looks."""
    plugin = make([], [], show_summary=True, summary_periods=list(PERIODS),
                  show_league_breakdown=True, **config)
    plugin.history = History(root / "assets/plugins/bet-tracker/uploads/history.json",
                             plugin.logger)
    plugin.api.get.return_value = None
    plugin.on_config_change({**plugin.config, "bets": rows})
    save(root, {"bet-tracker": plugin.config})
    return plugin


def results_rows():
    days = [(date.today() - timedelta(days=ago)).isoformat() for ago in (0, 3, 40, 400)]
    return [bet(ref="", game_date=days[0], result="won"),
            bet(ref="", game_date=days[1], result="lost", team="BUF", stake=50),
            bet(ref="", game_date=days[2], result="push", league="nba", team="LAL"),
            bet(ref="", game_date=days[3], result="won", stake=None, team="PHI"),
            bet(ref="", game_date="", result="won", bonus_bet=True, team="DAL"),
            bet(ref="", game_date=days[0], result="won", parlay="P", stake=10, odds=260),
            bet(ref="", game_date=days[0], result="won", parlay="P", stake=None, odds=None,
                league="nba", team="BOS"),
            bet(ref="", game_date="2099-01-01", team="NYG", stake=30),
            bet(ref="", game_date="2099-01-01", team="NYJ", stake=40, bonus_bet=True)]


def test_results_are_the_panels_own_numbers(root):
    plugin = followed(root, results_rows(), starting_wins=5, starting_profit=12.5,
                      starting_leagues=[{"league": "nhl", "wins": 2, "losses": 1}])
    code, answer = call(root, {"do": "results"})
    assert code == 0
    cards = {c["period"]: c for c in plugin.data["cards"] if c.get("summary")}
    for period, card in cards.items():
        total = answer["totals"][period]
        assert (total["record"], total["profit"], total["roi"]) == (
            card["record"], card["total"], card["roi"]), period
    assert answer["open"] == {"bets": cards["all"]["open_bets"], "at_risk": cards["all"]["at_risk"]}
    assert answer["open"] == {"bets": 2, "at_risk": 30}
    assert answer["starting"] == {"record": [5, 0, 0], "profit": 12.5, "leagues": {
        "nhl": {"record": [2, 1, 0], "profit": 0}}}
    assert len(answer["settled"]) == 6
    [parlay] = [b for b in answer["settled"] if b["kind"] == "parlay"]
    assert parlay["league"] == "mixed" and parlay["profit"] == 26 and len(parlay["legs"]) == 2
    assert {"game_date", "bonus_bet", "team", "line"} <= set(parlay["legs"][0])


def test_results_keep_deleted_bets_and_change_nothing(root):
    plugin = followed(root, results_rows())
    plugin.on_config_change({**plugin.config, "bets": []})
    path = root / "assets/plugins/bet-tracker/uploads/history.json"
    before = path.read_bytes(), (root / "config/config.json").read_bytes()
    answer = call(root, {"do": "results"})[1]
    assert len(answer["settled"]) == 6 and answer["open"]["bets"] == 0
    assert before == (path.read_bytes(), (root / "config/config.json").read_bytes())


def test_results_without_and_with_a_damaged_history(root):
    answer = call(root, {"do": "results"})[1]
    assert answer["settled"] == [] and answer["totals"]["all"] == {
        "record": [0, 0, 0], "profit": 0, "roi": None}
    path = root / "assets/plugins/bet-tracker/uploads/history.json"
    path.parent.mkdir(parents=True)
    path.write_text("{")
    code, answer = call(root, {"do": "results"})
    assert code == 1 and "history can't be read" in answer["message"]
    assert path.read_text() == "{"
    assert call(root, {"do": "results", "x": 1})[0] == 1
