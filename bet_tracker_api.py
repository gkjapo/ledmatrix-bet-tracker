"""Lets other programs add, list and remove bets, and read how they ended. API.md says how to call it.

The LEDMatrix web server runs this file for each call to its plugin action address, with
the request as JSON on standard input, and sends back the JSON printed here. So there is
no server or port of our own, and LEDMatrix's own password and API tokens guard it.

It changes the same Bets table as the settings page, and the panel picks that up as it
does any other save.
"""

import copy
import json
import os
import sys
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from bet_tracker_grading import GAME_TOTALS, LEAGUES
from bet_tracker_history import (
    PERIODS, in_period, read_saved, settled_time, starting_totals, tally,
)

HERE = Path(__file__).resolve().parent
NEED_LINE = ("spread", "over", "under", "team_over", "team_under")


class Refused(Exception):
    """The request can't be carried out. The text is for whoever wrote the client."""


def handle(request, rows, schema):
    """The answer to one request, and the table afterwards. Nothing is half done."""
    if not isinstance(request, dict):
        raise Refused("params must be an object")
    actions = {"add": (_add, {"bets"}), "list": (_list, set()), "remove": (_remove, {"refs"})}
    name = request.get("do")
    if not isinstance(name, str) or name not in actions:
        raise Refused('"do" must be "add", "list", "remove" or "results"')
    action, allowed = actions[name]
    unknown = sorted(set(request) - allowed - {"do"})
    if unknown:
        raise Refused(f"{name} doesn't take {', '.join(unknown)}")
    return action(request, rows, schema)


def _list(request, rows, schema):
    return {"bets": rows}, rows


def _remove(request, rows, schema):
    refs = request.get("refs")
    if not isinstance(refs, list) or not refs or not all(
            isinstance(ref, str) and ref.strip() for ref in refs):
        raise Refused('"refs" must be a list with the ref of each bet to remove')
    refs = list(dict.fromkeys(ref.strip() for ref in refs))
    known = {_ref(row) for row in rows}
    return ({"removed": [ref for ref in refs if ref in known],
             "not_found": [ref for ref in refs if ref not in known]},
            [row for row in rows if _ref(row) not in refs])


def _add(request, rows, schema):
    bets = request.get("bets")
    if not isinstance(bets, list) or not bets:
        raise Refused('"bets" must be a list with at least one bet')
    fresh = [_checked(bet, f"bets[{i}]", schema) for i, bet in enumerate(bets)]
    sent = [bet["ref"] for bet in fresh]
    if len(set(sent)) < len(sent):
        raise Refused("two of these bets have the same ref")
    known = {_ref(row) for row in rows}
    existing = [ref for ref in sent if ref in known]
    fresh = [bet for bet in fresh if bet["ref"] not in known]  # a repeated call is harmless
    _check_parlays(fresh, rows)
    most = schema["properties"]["bets"]["maxItems"]
    if len(rows) + len(fresh) > most:
        raise Refused(f"the table holds {most} bets and has {len(rows)}: delete some first")
    return {"added": [bet["ref"] for bet in fresh], "existing": existing}, fresh + rows


def results(saved, section, today):
    """Every settled bet, and the totals as the panel shows them."""
    settled = [bet for bet in saved if bet["result"]]
    waiting = [bet["legs"] for bet in saved if bet["in_table"] and not bet["result"]]
    at_risk = 0
    for legs in waiting:
        priced = next((leg for leg in legs if leg["stake"] is not None), legs[0])
        at_risk += 0 if priced["bonus"] else priced["stake"] or 0
    record, profit, leagues = starting_totals(section)
    totals = {period: tally([bet["result"] for bet in settled
                             if in_period(bet["result"], period, today)]) for period in PERIODS}
    whole = totals["all"]
    whole["record"] = [a + b for a, b in zip(whole["record"], record)]
    whole["profit"] = round(whole["profit"] + profit, 2)
    return {"today": today.isoformat(), "totals": totals,
            "open": {"bets": len(waiting), "at_risk": round(at_risk, 2)},
            "starting": {"record": record, "profit": profit, "leagues": leagues},
            "settled": [{**bet["result"], "settled_at": int(settled_time(bet)),
                         "legs": [_row(leg) for leg in bet["legs"]]} for bet in settled]}


def _row(leg):
    """A saved leg, under the names that the Bets table uses."""
    names = {"day": "game_date", "bonus": "bonus_bet"}
    return {"period": "game", "opponent": "",  # bets from before these existed
            **{names.get(name, name): value for name, value in leg.items()}}


def _today(config):
    try:
        zone = ZoneInfo(config.get("timezone") or "UTC")
    except (KeyError, ValueError, OSError, AttributeError, TypeError):
        zone = timezone.utc
    return datetime.now(zone).date()


def _ref(row):
    return str(row.get("ref") or "") if isinstance(row, dict) else ""


def _checked(bet, where, schema):
    """A complete table row, or Refused. The settings page is milder, because there you
    see the row; a client should hear about a mistake right away."""
    from jsonschema import Draft7Validator

    if not isinstance(bet, dict):
        raise Refused(f"{where} must be an object")
    item = copy.deepcopy(schema["properties"]["bets"]["items"])
    item["additionalProperties"] = False
    item["required"] = ["league", "game_date", "team", "bet_type"]
    for error in sorted(Draft7Validator(item).iter_errors(bet), key=lambda e: list(e.path)):
        raise Refused(" ".join([".".join([where, *map(str, error.path)]) + ":", error.message]))
    row = {name: bet.get(name, field.get("default")) for name, field in item["properties"].items()}
    row.update((name, value.strip()) for name, value in row.items() if isinstance(value, str))
    row["ref"] = row["ref"] or uuid.uuid4().hex
    league, kind = row["league"], row["bet_type"]
    if not row["team"]:
        raise Refused(f"{where}.team: is empty")
    try:
        if date.fromisoformat(row["game_date"]).isoformat() != row["game_date"]:
            raise ValueError
    except ValueError:
        raise Refused(f"{where}.game_date: must be a date such as 2027-01-31") from None
    played = schema["properties"]["bets_table"]["x-widget-config"]["periods"][league]
    if row["period"] not in ("game", *played):
        raise Refused(f"{where}.period: {league} has game, {', '.join(played)}")
    if kind in NEED_LINE and row["line"] is None:
        raise Refused(f"{where}.line: is needed for a {kind}")
    if kind == "draw" and LEAGUES[league][0] != "soccer":
        raise Refused(f"{where}.bet_type: a draw is for soccer only")
    if row["opponent"] and kind not in GAME_TOTALS:
        raise Refused(f"{where}.opponent: is for an over or under only")
    if row["odds"] is not None and abs(row["odds"]) < 100:
        raise Refused(f"{where}.odds: must be American odds, such as -110 or 150")
    return row


def _check_parlays(fresh, rows):
    def key(row):
        return str(row.get("parlay") or "").strip().casefold() if isinstance(row, dict) else ""

    used = {key(row) for row in rows}
    for name in dict.fromkeys(filter(None, map(key, fresh))):
        legs = [bet for bet in fresh if key(bet) == name]
        if name in used:  # it would join that parlay, which may have settled long ago
            raise Refused(f'parlay "{legs[0]["parlay"]}" is already in the table: '
                          "use a new name, and send all its legs in one call")
        for field in ("stake", "odds", "payout"):
            if sum(leg[field] is not None for leg in legs) > 1:
                raise Refused(f'parlay "{legs[0]["parlay"]}": put {field} on one leg only')


# -- the table, in LEDMatrix's settings file ------------------------------------------


@contextmanager
def _one_at_a_time():
    """Two calls at once would each save without the other's bets."""
    with open(__file__, "rb") as file:
        try:
            import fcntl
        except ImportError:  # Windows, for development only
            yield
            return
        fcntl.flock(file, fcntl.LOCK_EX)  # let go when the file is closed
        yield


def run(text, root):
    def no_such_number(name):
        raise ValueError(name)

    try:
        request = json.loads(text, parse_constant=no_such_number) if text.strip() else {}
    except ValueError:
        raise Refused("the request is not valid JSON") from None
    os.chdir(root)  # the core looks for its files from here
    sys.path.insert(0, str(root))
    from src.config_manager import ConfigManager

    plugin_id = json.loads((HERE / "manifest.json").read_text(encoding="utf-8"))["id"]
    schema = json.loads((HERE / "config_schema.json").read_text(encoding="utf-8"))
    with _one_at_a_time():
        manager = ConfigManager()
        config = manager.load_config()
        section = config.get(plugin_id)
        if not isinstance(section, dict):
            raise Refused("open Bet Tracker's settings page and save it once first")
        if isinstance(request, dict) and request.get("do") == "results":
            if len(request) > 1:
                raise Refused("results doesn't take anything else")
            try:
                saved = read_saved(
                    Path(root, "assets/plugins", plugin_id, "uploads/history.json"))
            except ValueError as error:
                raise RuntimeError(str(error)) from None
            return results(saved, section, _today(config))
        rows = section.get("bets")
        rows = rows if isinstance(rows, list) else []
        answer, after = handle(request, rows, schema)
        if after != rows:
            section["bets"] = after
            result = manager.save_config_atomic(config)
            if result.status.value != "success":
                raise RuntimeError("the settings file could not be saved")
    return answer


def main():
    # Only the answer may be printed, and the core logs to the same place.
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    silence = os.open(os.devnull, os.O_WRONLY)
    os.dup2(silence, 1)
    os.dup2(silence, 2)
    try:
        root = Path(os.environ.get("LEDMATRIX_ROOT") or HERE.parents[1]).resolve()
        answer, code = {"status": "success", **run(sys.stdin.read(), root)}, 0
    except Refused as error:
        answer, code = {"status": "error", "message": str(error)}, 1
    except Exception as error:  # the client still needs an answer it can read
        answer = {"status": "error", "message": f"Bet Tracker failed: {type(error).__name__}"}
        if isinstance(error, RuntimeError):
            answer["message"] += f": {error}"
        code = 1
    with out:
        json.dump(answer, out)
    return code


if __name__ == "__main__":
    sys.exit(main())
