"""Tests for text brightness, thickness and size."""

import json
from pathlib import Path

import pytest

from test_bet_tracker import VisualTestDisplayManager, bet, espn, make
from manager import GREEN, GREY, WHITE, thick_pixels

SIZES = [(64, 32), (96, 48), (128, 32), (64, 64), (128, 64), (192, 48), (256, 128)]
BETS = [bet(), bet(result="won", stake=1250), bet(parlay="A"), bet(team="BUF", parlay="A")]


def plugin_on(size=(128, 32), bets=BETS, **config):
    config = {"show_logos": False, **config}  # their colors would count as text
    plugin = make(bets, [espn()], show_league_breakdown=True, show_roi=True, **config)
    plugin.display_manager = VisualTestDisplayManager(*size)
    plugin.update()
    return plugin


def picture(plugin, index=0):
    plugin._draw_card(plugin.data["cards"][index], 0)
    return plugin.display_manager.image.copy()


def colors(plugin, index=0):
    image = picture(plugin, index)
    return {color for _, color in image.getcolors(image.width * image.height)}


def test_grey_text_can_be_as_white_as_the_rest():
    assert (153,) * 3 in colors(plugin_on())
    white = colors(plugin_on(amount_brightness=100))
    assert white == {(0, 0, 0), WHITE, GREEN}


def test_text_brightness_dims_words_and_numbers_alike():
    dim = colors(plugin_on(text_brightness=50))
    assert WHITE not in dim and {(128,) * 3, (76,) * 3, (0, 110, 35)} <= dim
    assert GREEN in dim  # the bar at the edge is not text


@pytest.mark.parametrize("value, expected", [
    (None, 1), ("", 1), ("x", 1), (0, .1), (-5, .1), (500, 1), (40, .4)])
def test_odd_brightness_values(value, expected):
    assert make([], [], text_brightness=value).brightness == pytest.approx(expected)


def test_a_save_applies_at_once():
    plugin = plugin_on()
    before = picture(plugin)
    plugin.on_config_change({**plugin.config, "text_thickness": "bold"})
    assert picture(plugin).tobytes() != before.tobytes()


@pytest.mark.parametrize("size", SIZES)
def test_bold_adds_light_and_stays_in_its_region(size):
    for thickness in ("normal", "bold"):
        plugin = plugin_on(size, text_thickness=thickness)
        write, regions = plugin._write, []
        plugin._write = lambda *pieces: (regions.extend(pieces), write(*pieces))
        for index in range(len(plugin.data["cards"])):
            regions.clear()
            image = picture(plugin, index)
            for text, region, *_ in regions:
                # nothing is drawn past the region's right end, up to the next region
                edge = region.x + region.w
                if edge < image.width and not any(r.x <= edge < r.x + r.w for _, r, *_ in regions):
                    column = image.crop((edge, region.y, edge + 1, region.y + region.h))
                    assert column.getbbox() is None, (text, size, thickness)


def test_bold_is_thicker():
    def lit(**config):
        return sum(1 for p in picture(plugin_on(**config)).convert("L").tobytes() if p)
    assert lit(text_thickness="bold") > 1.3 * lit()


@pytest.mark.parametrize("name, size", [("5x7", 7), ("5x8", 8), ("6x10", 10), ("6x12", 12)])
def test_thick_digits_can_be_told_apart(name, size):
    font = plugin_on().layout.font_manager.get_font(name, size)
    shapes = {digit: frozenset(thick_pixels(font, digit)) for digit in "0123456789"}
    assert len(set(shapes.values())) == 10
    zero = shapes["0"]  # open in the middle
    rows = sorted({y for _, y in zero})
    middle = [x for x, y in zero if y == rows[len(rows) // 2]]
    assert len(middle) < max(middle) - min(middle) + 1


@pytest.mark.parametrize("bold", ["normal", "bold"])
def test_words_and_numbers_on_a_row_have_one_size(bold):
    plugin = plugin_on(text_thickness=bold)
    used, fit = [], plugin.layout.fit_text
    plugin.draw_fit = lambda text, box, ladder, **kw: used.append(
        fit(text, box, ladder=ladder).family)
    box = plugin.layout.bounds
    row = box.left_col(40), box.right_col(60)
    plugin._write(("WIDE WORD", row[0], WHITE, "left"), ("+7", row[1], GREY, "right"))
    assert len(used) == 2 and len(set(used)) == 1


def test_one_text_that_is_cut_off_does_not_shrink_the_others():
    plugin = plugin_on()
    used, draw = [], plugin.draw_fit
    plugin.draw_fit = lambda *a, **kw: used.append(draw(*a, **kw)) or used[-1]
    box = plugin.layout.bounds
    plugin._write(("MUCH TOO LONG FOR THIS", box.left_col(20), WHITE, "left"),
                  ("+7", box.right_col(60), WHITE, "right"))
    assert used[0].family == "tom-thumb" and used[1].size_px > 12


def test_the_settings_page_keeps_the_old_look():
    props = json.loads(Path(__file__).with_name("config_schema.json").read_text(
        encoding="utf-8"))["properties"]
    plugin = make([], [])
    assert props["text_thickness"]["default"] == "normal" and not plugin.bold
    assert props["text_brightness"]["default"] == plugin.brightness * 100
    assert props["amount_brightness"]["default"] == plugin.grey_brightness * 100
