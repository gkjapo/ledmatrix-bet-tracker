"""Tests for the saved history. No network, and only invented bets."""

import json
import os
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

import manager
from bet_tracker_history import History, period_days
from manager import history_path
from test_bet_tracker import TODAY, bet, espn, final, make

DAY = date.fromisoformat(TODAY)
OLD = (DAY - timedelta(days=40)).isoformat()
SOON = (DAY + timedelta(days=3)).isoformat()


@pytest.fixture
def path(tmp_path):
    return tmp_path / "assets" / "plugins" / "bet-tracker" / "uploads" / "history.json"


def start(path, bets, events=(), **config):
    """A plugin as after a restart: nothing in memory but the file."""
    plugin = make(bets, list(events), **config)
    plugin.history = History(path, plugin.logger)
    plugin.update()
    return plugin


def save(plugin, bets, **config):
    plugin.on_config_change({**plugin.config, "bets": bets, **config})


def totals(plugin, period="all"):
    for card in (plugin.data or {"cards": []})["cards"]:
        if card.get("summary") and card["period"] == period:
            return card["record"], card["total"]
    return None


def won(**kw):
    return bet(result="won", odds=100, **{"game_date": OLD, "stake": 10, **kw})


def lost(**kw):
    return won(**{"stake": 20, **kw}) | {"result": "lost"}


def parlay(name="A", results=("won", "won"), **kw):
    teams = ("KC", "BUF", "DAL")
    return [won(parlay=name, team=team, stake=10 if i == 0 else None,
                **kw) | {"result": result, "odds": 300 if i == 0 else None}
            for i, (team, result) in enumerate(zip(teams, results))]


# -- deleting --------------------------------------------------------------

def test_deleting_rows_keeps_the_totals(path):
    plugin = start(path, [won(), lost(team="BUF")])
    save(plugin, [lost(team="BUF")])
    assert totals(plugin) == ([1, 1, 0], -10)
    save(plugin, [])
    assert totals(plugin) == ([1, 1, 0], -10) and plugin.display() is True


def test_an_automatic_result_is_saved_too(path):
    plugin = start(path, [bet(odds=100)], [final()])
    save(plugin, [])
    assert totals(plugin) == ([1, 0, 0], 20)


def test_an_open_bet_that_is_deleted_is_not_saved(path):
    plugin = start(path, [bet()], [espn()])
    save(plugin, [])
    assert plugin.data is None and plugin.history.bets == []


def test_clearing_old_rows_and_adding_a_bet_in_one_save(path):
    plugin = start(path, [won(), lost(team="BUF")])
    save(plugin, [bet(game_date=SOON, bet_type="spread", line=-3.5)])
    assert totals(plugin) == ([1, 1, 0], -10)
    assert plugin.data["cards"][-1]["open_bets"] == 1


# -- editing ---------------------------------------------------------------

@pytest.mark.parametrize("change, expected", [
    ({"result": "lost"}, ([0, 1, 0], -10)), ({"result": "push"}, ([0, 0, 1], 0)),
    ({"payout": 13}, ([1, 0, 0], 3)), ({"stake": 30}, ([1, 0, 0], 30)),
    ({"odds": 200}, ([1, 0, 0], 20)), ({"bet_type": "spread", "line": -3}, ([1, 0, 0], 10)),
    ({"team": "Chiefs"}, ([1, 0, 0], 10)), ({"league": "nba"}, ([1, 0, 0], 10)),
    ({"game_date": (DAY - timedelta(days=39)).isoformat()}, ([1, 0, 0], 10)),
    ({"game_number": 2}, ([1, 0, 0], 10)),
    ({"stake": 30, "odds": 200, "result": "lost"}, ([0, 1, 0], -30)),
])
@pytest.mark.parametrize("restart", [False, True])
def test_an_edit_replaces_its_entry(path, change, expected, restart):
    other = lost(team="BUF", stake=1)
    plugin = start(path, [won(), other])
    if restart:  # edited while the plugin was not running
        plugin = start(path, [{**won(), **change}, other])
    else:
        save(plugin, [{**won(), **change}, other])
    record, total = totals(plugin)
    assert ([record[0], record[1] - 1, record[2]], total + 1) == expected
    save(plugin, [])
    record, total = totals(plugin)
    assert ([record[0], record[1] - 1, record[2]], total + 1) == expected


def test_line_edit_is_graded_again(path):
    row = bet(bet_type="spread", line=-3, odds=100)
    plugin = start(path, [row], [final()])
    save(plugin, [{**row, "line": -9}])
    assert totals(plugin) == ([0, 1, 0], -20)


def test_one_row_deleted_and_another_edited_in_one_save(path):
    plugin = start(path, [won(), won(team="BUF", stake=5), won(team="DAL", stake=7)])
    save(plugin, [won(team="BUF", stake=5, payout=6), won(team="DAL", stake=7)])
    assert totals(plugin) == ([3, 0, 0], 18)


def test_a_settled_row_reused_for_a_coming_game_keeps_the_old_result(path):
    plugin = start(path, [won()])
    save(plugin, [won(game_date=SOON) | {"result": "auto"}])
    assert totals(plugin) == ([1, 0, 0], 10) and plugin.data["cards"][-1]["open_bets"] == 1


def test_the_replaced_result_stays_in_the_file(path):
    plugin = start(path, [won()])
    save(plugin, [won(stake=50)])
    replaced = json.loads(path.read_text())["replaced"]
    assert [old["result"]["profit"] for old in replaced] == [10]


# -- reopening -------------------------------------------------------------

def test_a_reopened_bet_leaves_until_it_settles_again(path):
    plugin = start(path, [won(game_date=TODAY)], [espn()])
    save(plugin, [won(game_date=TODAY) | {"result": "auto"}])
    plugin.update()  # its score was never needed before
    assert totals(plugin) == ([0, 0, 0], 0)
    plugin.days["nfl", TODAY]["fetched"] = 0
    plugin.api.get.return_value = {"events": [final()]}
    plugin.update()
    assert totals(plugin) == ([1, 0, 0], 10)


def test_removing_a_mistaken_bet_as_the_readme_says(path):
    plugin = start(path, [won()])
    save(plugin, [won(game_date="") | {"result": "auto"}])
    assert totals(plugin) == ([0, 0, 0], 0)
    save(plugin, [])
    assert plugin.data is None


@pytest.mark.parametrize("answer", [None, {"events": []}])
def test_missing_scores_do_not_reopen_a_bet(path, answer):
    start(path, [bet(odds=100)], [final()])
    plugin = make([bet(odds=100)], [])
    plugin.history = History(path, plugin.logger)
    plugin.api.get.return_value = answer
    plugin.update()
    assert totals(plugin) == ([1, 0, 0], 20) and plugin.data["cards"][-1]["open_bets"] == 0


def test_an_edit_waits_for_scores_before_it_drops_the_result(path):
    start(path, [bet(odds=100)], [final()])
    plugin = make([bet(odds=100, stake=30)], [])
    plugin.history = History(path, plugin.logger)
    plugin.api.get.return_value = None
    plugin.update()
    assert totals(plugin) == ([1, 0, 0], 20)
    plugin.failed.clear()
    plugin.api.get.return_value = {"events": [final()]}
    plugin.update()
    assert totals(plugin) == ([1, 0, 0], 30)


# -- never twice -----------------------------------------------------------

def test_saving_restarting_and_updating_never_count_twice(path):
    rows = [won(), lost(team="BUF"), *parlay()]
    plugin = start(path, rows)
    expected = totals(plugin)
    text = path.read_text()
    for _ in range(3):
        plugin.update()
        save(plugin, rows)
        plugin = start(path, rows)
    assert totals(plugin) == expected == ([2, 1, 0], 20) and path.read_text() == text


def test_identical_bets_are_separate(path):
    plugin = start(path, [won(), won()])
    assert totals(plugin) == ([2, 0, 0], 20)
    save(plugin, [won()])
    assert totals(plugin) == ([2, 0, 0], 20)
    save(plugin, [won(stake=30)])
    assert totals(plugin) == ([2, 0, 0], 40)


def test_a_deleted_row_that_comes_back_is_the_same_bet(path):
    plugin = start(path, [won(), lost(team="BUF")])
    save(plugin, [])
    save(plugin, [won(), lost(team="BUF")])
    assert totals(plugin) == ([1, 1, 0], -10)


def test_an_emptied_and_refilled_table_from_1_0(path):
    plugin = start(path, [won(), lost(team="BUF"), bet()], [espn()])  # first run of 1.1
    assert totals(plugin) == ([1, 1, 0], -10)
    assert len(json.loads(path.read_text())["bets"]) == 3


# -- parlays ---------------------------------------------------------------

def test_a_parlay_is_one_entry(path):
    plugin = start(path, parlay())
    save(plugin, [])
    assert totals(plugin) == ([1, 0, 0], 30) and len(plugin.history.bets) == 1


@pytest.mark.parametrize("order", [(0, 1, 2), (2, 1, 0), (1, 0, 2)])
def test_a_parlay_deleted_row_by_row_keeps_its_result(path, order):
    rows = parlay(results=("won", "lost", "won"))
    plugin = start(path, rows)
    left = dict(enumerate(rows))
    for i in order:
        del left[i]
        save(plugin, list(left.values()))
        assert totals(plugin) == ([0, 1, 0], -10)
        plugin = start(path, list(left.values()))
        assert totals(plugin) == ([0, 1, 0], -10)


def test_a_partly_deleted_parlay_can_be_put_back_and_corrected(path):
    rows = parlay(results=("won", "won", "lost"))
    plugin = start(path, rows)
    save(plugin, rows[1:])
    save(plugin, rows)
    save(plugin, rows[:2] + [{**rows[2], "result": "won"}])
    assert totals(plugin) == ([1, 0, 0], 30)


def test_editing_a_parlay(path):
    rows = parlay()
    plugin = start(path, rows)
    save(plugin, [{**rows[0], "payout": 25}, rows[1]])
    assert totals(plugin) == ([1, 0, 0], 15)
    save(plugin, [rows[0], {**rows[1], "result": "lost"}])
    assert totals(plugin) == ([0, 1, 0], -10)
    save(plugin, [rows[0], {**rows[1], "team": "Bills"}])
    assert totals(plugin) == ([1, 0, 0], 30)


def test_a_parlay_name_used_again_is_a_new_bet(path):
    plugin = start(path, parlay())
    save(plugin, [{**row, "game_date": SOON, "result": "auto"} for row in parlay()])
    assert totals(plugin) == ([1, 0, 0], 30)


def test_a_forgotten_parlay_name_joins_the_rows(path):
    rows = parlay()
    plugin = start(path, [{**row, "parlay": ""} for row in rows])
    assert totals(plugin)[0] == [2, 0, 0]
    save(plugin, rows)
    assert totals(plugin) == ([1, 0, 0], 30)
    save(plugin, [])
    assert totals(plugin) == ([1, 0, 0], 30)


def test_a_leg_added_later(path):
    rows = parlay(results=("won", "won", "lost"))
    plugin = start(path, rows[:2])
    save(plugin, rows)
    assert totals(plugin) == ([0, 1, 0], -10)


# -- money -----------------------------------------------------------------

def test_bonus_bets_cost_nothing_and_are_not_risked(path):
    plugin = start(path, [lost(bonus_bet=True), won(team="BUF")], show_roi=True)
    summary = plugin.data["cards"][-1]
    assert summary["total"] == 10 and summary["roi"] == 100


def test_payouts(path):
    plugin = start(path, [bet(payout=26.5), bet(team="BUF", payout=0)], [espn()])
    save(plugin, [])
    assert totals(plugin) == ([1, 1, 0], -13.5)


def test_roi_counts_pushes_as_risked(path):
    plugin = start(path, [won(), won(team="BUF", stake=30) | {"result": "push"}], show_roi=True)
    assert plugin.data["cards"][-1]["roi"] == 25


def test_roi_without_money_at_risk(path):
    plugin = start(path, [lost(bonus_bet=True)], show_roi=True, starting_profit=100)
    assert plugin.data["cards"][-1]["roi"] is None
    assert plugin.display(force_clear=True) is True


def test_starting_totals_count_in_all_time_only(path):
    plugin = start(path, [won()], summary_periods=["year", "all"], starting_wins=5,
                   starting_losses=4, starting_pushes=1, starting_profit=-12.5)
    assert totals(plugin) == ([6, 4, 1], -2.5)
    assert totals(plugin, "year")[0][1:] == [0, 0]


def test_starting_totals_show_without_any_bet(path):
    plugin = start(path, [], starting_profit=-3)
    assert totals(plugin) == ([0, 0, 0], -3)


LEAGUES_BEFORE = [{"league": "nfl", "wins": 30, "losses": 25, "pushes": 2, "profit": 140.5},
                  {"league": "nba", "wins": 10, "losses": 12, "pushes": None, "profit": None}]


def by_league(plugin):
    return {row["label"]: (row["record"], row["profit"]) for card in plugin.data["cards"]
            if card.get("breakdown") == "league" for row in card["rows"]}


def test_starting_leagues_add_up_when_overall_is_empty(path):
    plugin = start(path, [won()], starting_leagues=LEAGUES_BEFORE, show_league_breakdown=True,
                   summary_periods=["year", "all"])
    assert totals(plugin) == ([41, 37, 2], 150.5)
    assert totals(plugin, "year")[0][1] == 0
    assert by_league(plugin) == {"NFL": ([31, 25, 2], 150.5), "NBA": ([10, 12, 0], 0)}


def test_starting_overall_includes_the_leagues(path):
    plugin = start(path, [], starting_leagues=LEAGUES_BEFORE, starting_wins=100,
                   starting_losses=90)
    assert totals(plugin) == ([100, 90, 0], 140.5)  # no overall profit: the leagues' profit
    save(plugin, [], starting_profit=-20)
    assert totals(plugin) == ([100, 90, 0], -20)


def test_starting_leagues_odd_rows(path):
    rows = [None, {}, {"league": "cricket", "wins": 5}, {"league": "mlb"},
            {"league": "nhl", "wins": 1}, {"league": "nhl", "losses": 2, "profit": -5}]
    plugin = start(path, [], starting_leagues=rows, show_league_breakdown=True)
    assert by_league(plugin) == {"NHL": ([1, 2, 0], -5)} and totals(plugin) == ([1, 2, 0], -5)
    save(plugin, [], starting_leagues=[{}])
    assert plugin.data is None


def test_a_league_without_profit_shows_no_amount(path):
    plugin = start(path, [], starting_leagues=LEAGUES_BEFORE[1:], show_league_breakdown=True)
    drawn = []
    plugin.draw_fit = lambda text, *a, **k: drawn.append(text)
    plugin._draw_card(plugin.data["cards"][-1], 0)
    assert drawn == ["NBA", "10-12"]


# -- periods ---------------------------------------------------------------

def test_period_edges():
    assert period_days("week", date(2026, 3, 1)) == (date(2026, 2, 23), date(2026, 3, 1))
    assert period_days("week", date(2026, 3, 2)) == (date(2026, 3, 2), date(2026, 3, 8))
    assert period_days("month", date(2028, 2, 10)) == (date(2028, 2, 1), date(2028, 2, 29))
    assert period_days("month", date(2026, 12, 31)) == (date(2026, 12, 1), date(2026, 12, 31))
    assert period_days("year", date(2026, 1, 1)) == (date(2026, 1, 1), date(2026, 12, 31))


@pytest.mark.parametrize("utc_hour, today", [(3, [1, 0, 0]), (6, [0, 1, 0])])
def test_today_follows_the_local_time_zone(path, monkeypatch, utc_hour, today):
    moment = datetime(2026, 7, 2, utc_hour, tzinfo=timezone.utc)  # 11 pm on the 1st, 2 am on the 2nd

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment.astimezone(tz)

    monkeypatch.setattr(manager, "datetime", Clock)
    monkeypatch.setattr(time, "time", moment.timestamp)
    plugin = make([won(game_date="2026-07-01"), lost(game_date="2026-07-02")], [],
                  summary_periods=["today", "month"])
    plugin.history = History(path, plugin.logger)
    monkeypatch.setattr(type(plugin), "_zone", lambda self: manager.ZoneInfo("America/New_York"))
    plugin.update()
    assert totals(plugin, "today")[0] == today and totals(plugin, "month")[0] == [1, 1, 0]
    if utc_hour == 3:  # an hour before midnight: wake up right after it
        assert plugin.get_update_interval() == 3600
    monkeypatch.setattr(time, "time", lambda: moment.replace(hour=3, minute=50).timestamp())
    assert plugin.get_update_interval() == 601


def test_a_parlay_is_dated_by_its_last_leg(path):
    rows = parlay()
    rows[1]["game_date"] = TODAY
    plugin = start(path, rows, summary_periods=["today", "all"])
    assert totals(plugin, "today")[0] == [1, 0, 0]


def test_a_bet_without_a_date_is_in_all_time_only(path):
    plugin = start(path, [won(game_date="")], summary_periods=["year", "all"])
    assert totals(plugin, "year")[0] == [0, 0, 0] and totals(plugin)[0] == [1, 0, 0]


def test_the_default_is_all_time_as_in_1_0(path):
    plugin = start(path, [won()])
    assert [c["plain"] for c in plugin.data["cards"] if c.get("summary")] == [True]


# -- breakdowns ------------------------------------------------------------

def test_breakdowns(path):
    rows = [won(), lost(team="BUF"), won(league="nba", bet_type="over", line=200),
            *parlay(name="B")]
    rows[-1]["league"] = "nhl"
    plugin = start(path, rows, show_league_breakdown=True, show_bet_type_breakdown=True)
    save(plugin, [])
    found = {}
    for card in plugin.data["cards"]:
        for row in card.get("rows", []):
            found[card["breakdown"], row["label"]] = (row["record"], row["profit"])
    assert found == {
        ("league", "NFL"): ([1, 1, 0], -10), ("league", "NBA"): ([1, 0, 0], 10),
        ("league", "MIXED"): ([1, 0, 0], 30), ("kind", "ML"): ([1, 1, 0], -10),
        ("kind", "OVER"): ([1, 0, 0], 10), ("kind", "PARLAY"): ([1, 0, 0], 30)}


def test_hidden_amounts_on_the_new_screens(path):
    plugin = start(path, [won(), lost(team="BUF", stake=12.34)], hide_amounts=True, show_roi=True,
                   show_league_breakdown=True, show_bet_type_breakdown=True,
                   summary_periods=["today", "week", "month", "year", "all"], starting_profit=77)
    drawn = []
    plugin.draw_fit = lambda text, *a, **k: drawn.append(text)
    for card in plugin.data["cards"]:
        plugin._draw_card(card, 0)
    assert any("%" in text for text in drawn)
    assert not any("$" in text or "77" in text for text in drawn)


# -- the file --------------------------------------------------------------

def test_a_corrupt_file_is_moved_aside_and_the_panel_keeps_working(path, caplog):
    path.parent.mkdir(parents=True)
    for text in ("{oops", "[]", '{"schema_version": 99, "bets": [], "replaced": []}',
                 '{"schema_version": 1, "bets": [{}], "replaced": []}', ""):
        path.write_text(text)
        plugin = start(path, [won()])
        assert totals(plugin) == ([1, 0, 0], 10)
        assert text in [p.read_text() for p in path.parent.glob("history.json.unreadable-*")]
    assert len(list(path.parent.glob("*.unreadable-*"))) == 5
    assert "KC" not in caplog.text


def test_a_failed_write_warns_once_and_is_retried(path, monkeypatch):
    plugin = make([won()], [])
    plugin.history = History(path, plugin.logger)
    warnings = []
    monkeypatch.setattr(plugin.logger, "warning", lambda *a: warnings.append(a))

    def full(*args):
        raise OSError("No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", full)
        for _ in range(3):
            plugin.update()
        assert totals(plugin) == ([1, 0, 0], 10) and plugin.get_update_interval() == 300
        assert len(warnings) == 1 and list(path.parent.iterdir()) == []
    plugin.update()
    assert path.exists() and plugin.get_update_interval() == 3600


def test_a_file_that_cannot_be_read_is_not_overwritten(path, monkeypatch):
    start(path, [won()])
    before = path.read_text()
    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_text", lambda *a, **k: (_ for _ in ()).throw(PermissionError()))
        plugin = start(path, [lost(team="BUF")])
        assert totals(plugin) == ([0, 1, 0], -20)
    assert path.read_text() == before
    plugin.update()
    assert totals(plugin) == ([1, 1, 0], -10)


def test_a_restored_backup_is_picked_up(path):
    plugin = start(path, [won()])
    backup = path.read_text()
    save(plugin, [won(), lost(team="BUF")])
    path.write_text(backup)
    save(plugin, [])
    assert totals(plugin) == ([1, 0, 0], 10)


def test_removing_the_file_starts_over(path):
    plugin = start(path, [won(), lost(team="BUF")])
    save(plugin, [won()])
    path.unlink()
    plugin.update()
    assert totals(plugin) == ([1, 0, 0], 10)


def test_display_never_touches_the_disk(path, monkeypatch):
    plugin = start(path, [won()], show_league_breakdown=True)

    def refuse(*args, **kwargs):
        raise AssertionError("disk")

    monkeypatch.setattr(History, "_look", refuse)
    monkeypatch.setattr(History, "_save", refuse)
    monkeypatch.setattr(plugin.history, "path", None)
    assert plugin.display(force_clear=True) and plugin.get_vegas_content()


def test_previews_do_not_use_the_real_file():
    assert make([won()], []).history.path is None

    class CacheManager:  # like the display's own
        pass

    root = Path(manager.base_plugin.__file__).resolve().parents[2]
    assert history_path("bet-tracker", CacheManager()) == (
        root / "assets/plugins/bet-tracker/uploads/history.json")


def test_new_schema_defaults_match_the_code():
    props = json.loads((Path(__file__).with_name("config_schema.json")).read_text(encoding="utf-8"))
    props, plugin = props["properties"], make([], [])
    assert plugin.periods == props["summary_periods"]["default"]
    assert props["starting_leagues"]["default"] == [] and plugin.start_leagues == {}
    assert [plugin.show_roi, plugin.show_leagues, plugin.show_types] == [
        props[name]["default"] for name in
        ("show_roi", "show_league_breakdown", "show_bet_type_breakdown")]
    assert plugin.show_logos == props["show_logos"]["default"]
    assert plugin.start_record + [plugin.start_profit] == [
        props[f"starting_{name}"]["default"] for name in ("wins", "losses", "pushes", "profit")]


# -- new rows on top ------------------------------------------------------------------------

def test_a_bet_added_on_top_does_not_disturb_the_others(path):
    bets = [won(), lost(), parlay()[0], parlay()[1]]
    plugin = start(path, bets)
    before = totals(plugin)
    new = bet(team="GB", game_date="2099-01-01")
    save(plugin, [new] + bets)
    assert totals(plugin) == before
    assert len(plugin.history.bets) == 4


def test_two_edits_stay_with_their_own_bets_when_one_is_added_on_top(path):
    first, second = won(stake=10), won(stake=20)
    plugin = start(path, [first, second])
    saved = {bet["rows"][0]["stake"]: bet for bet in plugin.history.bets}
    top = bet(team="GB", game_date="2099-01-01")
    save(plugin, [top, dict(first, stake=30), dict(second, stake=40)])
    assert saved[10]["rows"][0]["stake"] == 30
    assert saved[20]["rows"][0]["stake"] == 40


def test_the_settings_page_helper_is_declared():
    import json
    from pathlib import Path
    root = Path(__file__).parent
    schema = json.loads((root / "config_schema.json").read_text(encoding="utf-8"))
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    name = schema["properties"]["bets_table"]["x-widget"]
    assert name in [widget["name"] for widget in manifest["widgets"]]
    script = (root / "widgets" / f"{name}.js").read_text(encoding="utf-8")
    assert f"register('{name}'" in script
    order = schema["x-propertyOrder"]
    assert order.index("bets_table") == order.index("bets") + 1


# -- how long settled bets stay ---------------------------------------------------------------

def shown(plugin):
    return sum(not card.get("summary") for card in (plugin.data or {"cards": []})["cards"])


@pytest.fixture
def clock(monkeypatch):
    now = [time.time()]
    monkeypatch.setattr(time, "time", lambda: now[0])
    return now


def test_hours_count_from_when_the_bet_settles(path, clock):
    plugin = start(path, [bet()], [espn()], settled_days=3, settled_unit="hours")
    clock[0] += 3600
    plugin.api.get.return_value = {"events": [final()]}
    plugin.update()
    assert plugin.history.bets[0]["settled_at"] == int(clock[0])
    clock[0] += 3 * 3600 - 60
    plugin.update()
    assert shown(plugin) == 1
    assert plugin.get_update_interval() <= 61  # wakes up to take it off
    clock[0] += 61
    plugin.update()
    assert shown(plugin) == 0 and totals(plugin)[0] == [1, 0, 0]


def test_the_hours_go_on_after_a_restart_and_a_correction(path, clock):
    config = {"settled_days": 2, "settled_unit": "hours"}
    start(path, [bet()], [final()], **config)
    clock[0] += 3600
    plugin = start(path, [bet()], [final()], **config)
    save(plugin, [bet(stake=50)])
    assert shown(plugin) == 1
    clock[0] += 3601
    plugin.update()
    assert shown(plugin) == 0


def test_an_old_bet_added_late_does_not_look_new(path, clock):
    plugin = start(path, [won()], settled_days=5, settled_unit="hours")
    assert shown(plugin) == 0 and totals(plugin)[0] == [1, 0, 0]


def test_bets_settled_by_an_older_version(path, clock):
    start(path, [won(), won(game_date=TODAY)])
    saved = json.loads(path.read_text(encoding="utf-8"))
    for old in saved["bets"]:
        del old["settled_at"]
    path.write_text(json.dumps(saved), encoding="utf-8")
    plugin = start(path, [won(), won(game_date=TODAY)], settled_days=5, settled_unit="hours")
    assert shown(plugin) == 1


def test_zero_hours_and_open_bets(path, clock):
    plugin = start(path, [bet(), bet(team="BUF", result="lost")], [espn()],
                   settled_days=0, settled_unit="hours")
    assert shown(plugin) == 1


@pytest.mark.parametrize("ago, days, expected", [(0, 0, 1), (1, 0, 0), (1, 1, 1), (2, 1, 0), (7, 7, 1)])
def test_days_count_from_the_game(path, ago, days, expected):
    day = (DAY - timedelta(days=ago)).isoformat()
    plugin = start(path, [won(game_date=day)], settled_days=days)
    assert shown(plugin) == expected and plugin._next_expiry is None


def test_days_are_the_default():
    props = json.loads((Path(__file__).with_name("config_schema.json")).read_text(
        encoding="utf-8"))["properties"]
    assert props["settled_unit"]["default"] == "days" and not make([], []).settled_hours
