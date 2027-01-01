"""Tests for live priority, in LEDMatrix's own run loop on a fake clock.

They need the LEDMatrix source tree, because its test helpers run the loop.
"""

import json
import os
import time
from pathlib import Path

import pytest

from test_bet_tracker import bet, espn, final, make

os.environ.setdefault("EMULATOR", "true")
loop = pytest.importorskip("test._run_loop_harness")


@pytest.fixture(autouse=True)
def own_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # the emulator writes its settings to the current folder


def rotate(tmp_path, *others, events=None, horizon=400, vegas=False, bets=1, seconds=60, **config):
    """The screens shown, as (mode, seconds), with Bet Tracker second in the rotation."""
    harness = loop.RunLoopHarness(tmp_path, horizon=horizon)
    real = make([bet(stake=20 + i) for i in range(bets)], events or [espn()],
                **{"live_priority": True, **config})
    real.update()

    class Plugin(loop.FakePlugin):
        has_live_priority = staticmethod(real.has_live_priority)
        has_live_content = real.has_live_content

        def get_live_modes(self):
            return list(self.modes)

        def display(self, display_mode=None, force_clear=False):
            real.display(force_clear=force_clear)
            return super().display(display_mode, force_clear)

    others = others or (loop.FakePlugin("clock", ["clock"], duration=15),
                        loop.FakePlugin("weather", ["weather"], duration=20))
    harness.add_plugin(others[0])
    harness.add_plugin(Plugin("bet-tracker", ["bets"], duration=seconds))
    for other in others[1:]:
        harness.add_plugin(other)
    if vegas:
        harness.enable_vegas(cycle=30)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(time, "monotonic", lambda: harness.clock.now)
        return [(row[1], row[2]) for row in harness.run()["screens"]][:-1]


def test_live_bets_come_back_after_each_other_plugin(tmp_path):
    shown = rotate(tmp_path)
    assert shown[:6] == [("bets", 60), ("clock", 15), ("bets", 60), ("weather", 20),
                         ("bets", 60), ("clock", 15)]


def test_hold_keeps_the_panel(tmp_path):
    assert {mode for mode, _ in rotate(tmp_path, live_priority_style="hold")} == {"bets"}


@pytest.mark.parametrize("config", [{"live_priority": False}, {"events": [final()]}])
def test_otherwise_the_rotation_is_as_usual(tmp_path, config):
    assert rotate(tmp_path, **config)[:4] == [
        ("clock", 15), ("bets", 60), ("weather", 20), ("clock", 15)]


def test_long_and_scrolling_screens_are_not_cut_short(tmp_path):
    long = loop.FakePlugin("ticker", ["ticker"], duration=120, needs_high_fps=True)
    shown = rotate(tmp_path, long, loop.FakePlugin("clock", ["clock"], duration=15), horizon=600)
    assert all(abs(seconds - 120) < 1 for mode, seconds in shown if mode == "ticker")
    assert {"ticker", "clock", "bets"} == {mode for mode, _ in shown}


def test_a_plugin_with_nothing_to_show_does_not_count_as_a_turn(tmp_path):
    empty = loop.FakePlugin("empty", ["empty"], content=lambda t, mode: False)
    shown = rotate(tmp_path, loop.FakePlugin("clock", ["clock"], duration=15), empty)
    modes = [mode for mode, _ in shown if mode != "empty"]
    assert modes[:4] == ["bets", "clock", "bets", "clock"]


def test_another_live_plugin_alternates(tmp_path):
    football = loop.FakePlugin("football", ["nfl_live"], duration=30, live=(0, 1000),
                               live_priority=True)
    modes = [mode for mode, _ in rotate(
        tmp_path, loop.FakePlugin("clock", ["clock"], duration=15), football)]
    assert all(a != b for a, b in zip(modes, modes[1:])) and {"bets", "nfl_live"} <= set(modes)


def test_the_vegas_ticker_gets_its_turns(tmp_path):
    modes = [mode for mode, _ in rotate(tmp_path, vegas=True)]
    assert modes[:4] == ["bets", "<vegas>", "bets", "<vegas>"]


def test_others_who_ask_get_the_plain_answer():
    plugin = make([bet()], [espn()], live_priority=True)
    plugin.update()
    plugin.display(force_clear=True)
    assert plugin.has_live_content()


def test_each_turn_starts_with_a_live_bet(monkeypatch):
    start = "2099-01-01T00:00Z"
    events = [espn(), espn(("PHI", "Philadelphia Eagles", 0), ("DAL", "Dallas Cowboys", 0),
                           state="pre", status="STATUS_SCHEDULED", start=start)]
    plugin = make([bet(), bet(team="BUF")] + [bet(team="DAL", stake=i) for i in range(5, 10)],
                  events, live_priority=True, seconds_per_bet=10, max_duration=30)
    plugin.update()
    clock, turns = [100.0], []
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    for _ in range(6):
        turn = []
        for second in range(30):
            plugin.display(force_clear=second == 0)
            card = id(plugin._current(plugin.data["cards"]))
            if card not in turn:
                turn.append(card)
            clock[0] += 1
        turns.append(turn)
        clock[0] += 60
    cards = {id(card): plugin._screen(card) for card in plugin.data["cards"]}
    assert all(cards[turn[0]] == "live" for turn in turns)
    assert {card for turn in turns for card in turn} == set(cards)  # nothing is left out


def screens_shown(plugin, monkeypatch, seconds, turns=8):
    clock, shown = [100.0], set()
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    for _ in range(turns):
        for second in range(seconds):
            plugin.display(force_clear=second == 0)
            shown.add(plugin._screen(plugin._current(plugin.data["cards"])))
            clock[0] += 1
        clock[0] += 60
    return shown


@pytest.mark.parametrize("seconds", [20, 30, 31, 45, 60])
@pytest.mark.parametrize("priority", [True, False])
def test_a_time_on_the_rotation_page_leaves_no_screen_out(monkeypatch, seconds, priority):
    plugin = make([bet(), bet(team="BUF"), bet(result="won")], [espn()], live_priority=priority,
                  live_seconds=30, summary_seconds=10)
    plugin.global_config = {"display": {"display_durations": {"bet_tracker": seconds}}}
    plugin.update()
    assert screens_shown(plugin, monkeypatch, seconds) == {"live", "settled", "summary"}


def test_schema():
    props = json.loads(Path(__file__).with_name("config_schema.json").read_text(
        encoding="utf-8"))["properties"]
    assert props["live_priority_style"]["default"] == "turns" and make([], []).take_turns


def test_the_core_does_not_repeat_the_request_to_clear(tmp_path):
    """Why display() checks the canvas itself: a skipped first frame is not made up for."""
    harness, asked = loop.RunLoopHarness(tmp_path, horizon=40), []

    class Plugin(loop.FakePlugin):
        def display(self, display_mode=None, force_clear=False):
            asked.append(force_clear)
            return super().display(display_mode, force_clear)

    harness.add_plugin(loop.FakePlugin("weather", ["weather"], duration=10))
    harness.add_plugin(Plugin("bet-tracker", ["bets"], duration=20))
    lock = harness.pm.get_plugin_lock("bet-tracker")
    lock.acquire()  # update() is running
    harness.clock.at(12.5, lock.release)
    harness.run()
    assert asked and not any(asked)
