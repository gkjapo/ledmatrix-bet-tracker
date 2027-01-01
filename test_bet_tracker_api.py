"""Tests for the API. The last ones run it as the LEDMatrix web server does."""

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import src
from bet_tracker_api import Refused, handle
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
