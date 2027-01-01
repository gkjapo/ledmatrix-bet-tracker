"""Tests for the team logos. No network, and the logos are plain colored squares."""

import itertools
import logging

import pytest
from PIL import Image

import bet_tracker_logos
from bet_tracker_grading import slim_events
from bet_tracker_logos import MAX_DOWNLOADS, Logos, team_key
from src.plugin_system.testing import VisualTestDisplayManager
from test_bet_tracker import bet, espn, final, make

URL = "https://a.espncdn.com/i/teamlogos/soccer/500/{}.png"
DARK = "https://a.espncdn.com/i/teamlogos/soccer/500-dark/{}.png"
RED, BLUE = (200, 0, 0), (0, 0, 200)


def team(abbr="BRE", number="337", url=URL):
    return {"abbr": abbr, "id": number, "logo": url.format(number)}


def put(path, color=RED, size=(40, 40)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", size, (*color, 255)).save(path)


@pytest.fixture
def fetched(monkeypatch):
    calls = []

    def download(league, number, abbr, path, url, create_placeholder):
        calls.append(url)
        put(path)
        return True

    monkeypatch.setattr(bet_tracker_logos, "download_missing_logo", download)
    return calls


def logos(root, download=True):
    return Logos(root, "bet-tracker", download, logging.getLogger("test"))


def test_shipped_logos_are_used_without_a_download(tmp_path, fetched):
    put(tmp_path / "assets/sports/nfl_logos/KC.png")
    store = logos(tmp_path)
    store.want([("nfl", team("KC", "12"))])
    store.load()
    assert store.get("nfl-12") and fetched == [] and store.missing() == []


def test_teams_sharing_an_abbreviation_get_their_own_logo(tmp_path, fetched):
    put(tmp_path / "assets/sports/soccer_logos/BRE.png", BLUE)  # one of the two, but which?
    store = logos(tmp_path)
    store.want([("epl", team(number="337")), ("ligue1", team(number="6997"))])
    store.load()
    assert fetched == [DARK.format(337), DARK.format(6997)]
    assert store.get("epl-337").getpixel((5, 5))[:3] == RED
    again = logos(tmp_path)  # after a restart they come from the disk
    again.want([("epl", team(number="337"))])
    again.load()
    assert again.get("epl-337") and len(fetched) == 2


def test_a_logo_saved_by_an_older_version_is_replaced(tmp_path, fetched):
    put(tmp_path / "assets/plugins/bet-tracker/logos/ncaaf-2294.png", (0, 0, 0))  # Iowa: black
    store = logos(tmp_path)
    store.want([("ncaaf", team("IOWA", "2294"))])
    store.load()
    assert fetched == [DARK.format(2294)]
    assert store.get("ncaaf-2294").getpixel((5, 5))[:3] == RED


@pytest.mark.parametrize("saved", [True, False])
def test_a_team_without_a_dark_version_gets_the_usual_one(tmp_path, monkeypatch, saved):
    calls = []

    def download(league, number, abbr, path, url, create_placeholder):
        calls.append(url)
        if "-dark" in url:
            return False
        put(path)
        return True

    monkeypatch.setattr(bet_tracker_logos, "download_missing_logo", download)
    if saved:
        put(tmp_path / "assets/plugins/bet-tracker/logos/epl-337.png")
    store = logos(tmp_path)
    store.want([("epl", team())])
    store.load()
    store.load()
    assert calls == [DARK.format(337)] + ([] if saved else [URL.format(337)])
    assert store.get("epl-337") and store.missing() == []


def test_a_long_table_downloads_over_several_updates(tmp_path, fetched):
    store = logos(tmp_path)
    store.want([("epl", team(number=str(n))) for n in range(MAX_DOWNLOADS + 2)])
    store.load()
    assert len(fetched) == MAX_DOWNLOADS and len(store.missing()) == 2
    store.load()
    assert store.missing() == []


def test_a_failed_download_waits_before_the_next_try(tmp_path, monkeypatch):
    calls = []

    def fail(*args, **kwargs):
        calls.append(1)
        raise OSError("offline")

    monkeypatch.setattr(bet_tracker_logos, "download_missing_logo", fail)
    store = logos(tmp_path)
    store.want([("epl", team())])
    store.load()
    store.load()
    assert len(calls) == 2 and store.missing() == [] and store.get("epl-337") is None


@pytest.mark.parametrize("url", ["", "http://a.espncdn.com/x.png", "file:///etc/passwd",
                                 "https://a.espncdn.com.example.com/x.png",
                                 "https://a.espncdn.com@example.com/x.png"])
def test_only_espn_addresses_are_downloaded(tmp_path, fetched, url):
    store = logos(tmp_path)
    store.want([("epl", {**team(), "logo": url})])
    store.load()
    assert fetched == []


def test_odd_names_never_leave_the_folders(tmp_path):
    assert team_key("epl", team(number="../../x", abbr="A")) == "epl-A"
    store = logos(tmp_path)
    assert store._shipped("nfl", team("../KC")) is None


def test_previews_do_not_download(tmp_path, fetched):
    store = logos(tmp_path, download=False)
    store.want([("epl", team())])
    store.load()
    assert fetched == [] and not any(tmp_path.iterdir())
    assert make([bet()], []).logos.download is False


def test_a_damaged_file_is_not_shown(tmp_path):
    path = tmp_path / "assets/sports/nfl_logos/KC.png"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"not a picture")
    store = logos(tmp_path)
    store.want([("nfl", team("KC", ""))])
    store.load()
    assert store.get("nfl-KC") is None


def panel(size, bets, events, root, **config):
    plugin = make(bets, events, **config)
    plugin.display_manager = VisualTestDisplayManager(*size)
    plugin.logos = logos(root, download=False)
    plugin.update()
    return plugin


def drawn(plugin, card, elapsed=0):
    texts, images, plain = [], [], plugin.draw_fit

    def text(value, *args, **kwargs):
        fit = plain(value, *args, **kwargs)
        texts.append((value, fit.text))
        return fit

    plugin.draw_fit = text
    plugin.draw_image = lambda image, *args, **kwargs: images.append(image)
    plugin._draw_card(card, elapsed)
    return texts, images


SIZES = [(96, 48), (128, 32), (64, 64), (128, 64), (128, 96), (256, 32), (256, 128)]


def league(root, abbrs=("BUF", "KC")):
    for abbr in abbrs:
        put(root / f"assets/sports/nfl_logos/{abbr}.png")


@pytest.mark.parametrize("size", SIZES)
def test_both_logos_and_nothing_cut_off(tmp_path, size):
    league(tmp_path)
    for scores, detail in itertools.product([(14, 21), (108, 112)],
                                            ["4:12 - 3rd", "End of 3rd", "Halftime", "0:09 - OT"]):
        event = espn(("BUF", "Buffalo Bills", scores[0]), ("KC", "Kansas City Chiefs", scores[1]),
                     detail=detail)
        rows = [bet(bet_type="spread", line=-13.5, stake=1250, odds=120),
                bet(bet_type="over", line=247.5, stake=50),
                *[bet(parlay="A", bet_type="spread", line=-13.5, odds=1250 if i == 0 else None,
                      stake=100 if i == 0 else None) for i in range(4)]]
        plugin = panel(size, rows, [event], tmp_path)
        for card in plugin.data["cards"][:3]:
            texts, images = drawn(plugin, card)
            assert len(images) == 2
            assert [t for t in texts if t[0] != t[1]] == [], (detail, scores)


@pytest.mark.parametrize("config, size, shipped", [
    ({"show_logos": False}, (128, 32), ("BUF", "KC")), ({}, (64, 32), ("BUF", "KC")),
    ({}, (128, 32), ("KC",))])
def test_text_only(tmp_path, config, size, shipped):
    league(tmp_path, shipped)
    plugin = panel(size, [bet()], [final()], tmp_path, **config)
    texts, images = drawn(plugin, plugin.data["cards"][0])
    assert images == [] and "BUF 14 KC 21" in [value for value, _ in texts]


def test_hidden_amounts_with_logos(tmp_path):
    league(tmp_path)
    for size in SIZES:
        plugin = panel(size, [bet(), bet(result="won"), bet(parlay="A"), bet(parlay="A")],
                       [espn()], tmp_path, hide_amounts=True)
        for card in plugin.data["cards"]:
            assert not any("$" in value for value, _ in drawn(plugin, card)[0])


def test_drawing_reads_no_files(tmp_path, monkeypatch):
    league(tmp_path)
    plugin = panel((128, 32), [bet()], [espn()], tmp_path)
    monkeypatch.setattr(Image, "open", None)
    assert plugin.display(force_clear=True) and len(plugin.get_vegas_content()) == 2


def test_turning_logos_on_does_not_wait_for_the_next_score(tmp_path):
    league(tmp_path)
    plugin = panel((128, 32), [bet()], [final()], tmp_path, show_logos=False)
    assert plugin.get_update_interval() == 3600
    plugin.on_config_change({**plugin.config, "show_logos": True})
    assert plugin.get_update_interval() == 5
    plugin.update()
    assert plugin.get_update_interval() == 3600


def test_scores_saved_by_an_older_version_still_work(tmp_path):
    league(tmp_path)
    events = slim_events({"events": [final()]})
    for side in ("home", "away"):
        del events[0][side]["id"], events[0][side]["logo"]
    plugin = make([bet()], [])
    plugin.logos = logos(tmp_path)
    plugin.cache_manager.set(f"bet-tracker_nfl_{bet()['game_date']}",
                             {"fetched": 1, "events": events})
    plugin.update()
    assert len(drawn(plugin, plugin.data["cards"][0])[1]) == 2


# -- after another plugin --------------------------------------------------------------------

@pytest.mark.parametrize("size", [(128, 32), (128, 64), (64, 32)])
def test_a_turn_whose_first_frame_was_skipped_still_starts_clean(size):
    """The core skips it while update() runs, and the request to clear goes with it."""
    def start(force_clear):
        plugin = make([bet()], [espn()])
        plugin.display_manager = VisualTestDisplayManager(*size)
        plugin.logos.images = {team_key("nfl", team): Image.new("RGBA", (40, 40), (200, 0, 0, 255))
                               for team in ({"abbr": "BUF"}, {"abbr": "KC"})}
        plugin.update()
        # As the Weather plugin does: its own picture, with draw still on the old one.
        weather = Image.new("RGB", size, (0, 0, 255))
        plugin.display_manager.image = weather
        plugin.display(force_clear=force_clear)
        return plugin, weather

    (usual, _), (skipped, weather) = start(True), start(False)
    assert skipped.display_manager.image.tobytes() == usual.display_manager.image.tobytes()
    assert weather.getcolors() == [(size[0] * size[1], (0, 0, 255))]  # left as it was


def test_the_canvas_is_cleared_once_per_turn():
    plugin = make([bet()], [espn()])
    plugin.update()
    plugin.display(force_clear=True)
    canvas = plugin.display_manager.image
    plugin.display()
    assert plugin.display_manager.image is canvas
