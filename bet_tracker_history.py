"""Bet Tracker history: settled bets that still count after their row is deleted.

The plugin only sees the table before and after a save, and rows have no id. So the
last table seen is saved too, and sync() works out which old bet each new row is.
When it can't tell, it keeps the old bet: counting one twice can be seen and
corrected, losing one can't.

A saved bet is a dict:
  legs      the rows its result was worked out from
  rows      its rows as last seen in the table; fewer than legs if frozen
  in_table  False once the rows were deleted
  frozen    True when part of a settled parlay was deleted: the result stays as it is
  stale     True when a row was edited and the new result isn't known yet
  settled_at  when its result was first seen, in seconds since 1970; only once settled
  result    None while open, or {"state", "profit", "risked", "day", "league", "kind"}
"""

import json
import os
import tempfile
import threading
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from bet_tracker_grading import LEAGUES, number

SCHEMA_VERSION = 1
MAX_REPLACED = 200  # results that an edit replaced; kept in the file, never counted

GAME = ("league", "day", "team", "game_number")
PICK = GAME + ("period", "bet_type", "line")
# The opponent only helps to find the game, so adding it never makes another bet.
FIELDS = PICK + ("opponent", "odds", "stake", "payout", "bonus", "result")
PERIODS = ("today", "week", "month", "year", "all")


# -- which old bet is this row? --------------------------------------------

def _part(leg, fields):
    # Bets saved before 1.5 have no period: they were all on the whole game. Those
    # saved before 1.7 have no opponent.
    return tuple(leg.get(f, "").casefold() if f in ("team", "opponent") else
                 leg.get(f, "game") if f == "period" else leg[f] for f in fields)


def _key(legs):
    return tuple(_part(leg, FIELDS) for leg in legs)


def _picks(legs):
    return Counter(_part(leg, PICK) for leg in legs)


def _terms(legs):
    """The stake and odds of a bet; a parlay has them on one of its rows."""
    priced = next((leg for leg in legs if leg["stake"] is not None), legs[0])
    return priced["stake"], priced["odds"]


def is_edit(old, new, settled, today):
    """Whether a bet with these new rows is the old bet, corrected."""
    if len(old) != len(new):
        return False
    if Counter(_part(leg, GAME) for leg in old) == Counter(_part(leg, GAME) for leg in new):
        # The same game, or games. But a settled first half whose row now has another
        # half and other terms is more likely a new bet on that game.
        def differ(*fields):
            return (Counter(_part(leg, GAME + fields) for leg in old)
                    != Counter(_part(leg, GAME + fields) for leg in new))
        return not (settled and differ("period")
                    and (differ("bet_type", "line") or _terms(old) != _terms(new)))
    gone = list((_picks(old) - _picks(new)).elements())
    came = list((_picks(new) - _picks(old)).elements())
    if len(gone) != 1 or _terms(old) != _terms(new):
        return False
    changed = [name for name, a, b in zip(PICK, gone[0], came[0]) if a != b]
    if len(changed) != 1 or changed[0] not in GAME:
        return False
    # A settled row moved to a coming game is more likely reused for a new bet.
    return not (settled and changed == ["day"] and came[0][1] >= today.isoformat())


def _likeness(old, new):
    same = sum((Counter(_key(old)) & Counter(_key(new))).values()) * len(FIELDS)
    return same + sum(a == b for x, y in zip(_key(old), _key(new)) for a, b in zip(x, y))


def settled_time(bet):
    """When a settled bet was settled, as near as can be told."""
    at = bet.get("settled_at")
    return at if isinstance(at, (int, float)) else _settled_by(bet["legs"])


def _settled_by(legs):
    """Now, or earlier if the games were over by then: a game on one US day has ended by
    noon UTC on the next. So an old bet that is only now added doesn't look new."""
    days = [leg["day"] for leg in legs if leg["day"]]
    if not days:
        return int(time.time())
    noon = datetime.fromisoformat(max(days)).replace(hour=12, tzinfo=timezone.utc)
    return int(min(time.time(), (noon + timedelta(days=1)).timestamp()))


# -- adding up -------------------------------------------------------------

def period_days(period, today):
    """(first day, last day) of a period, or None for all time. Weeks start on Monday."""
    if period == "today":
        return today, today
    if period == "week":
        start = today - timedelta(days=today.weekday())
        return start, start + timedelta(days=6)
    if period == "month":
        start = today.replace(day=1)
        return start, (start + timedelta(days=31)).replace(day=1) - timedelta(days=1)
    if period == "year":
        return today.replace(month=1, day=1), today.replace(month=12, day=31)
    return None


def in_period(result, period, today):
    days = period_days(period, today)
    if days is None:
        return True
    return bool(result["day"]) and days[0] <= date.fromisoformat(result["day"]) <= days[1]


def tally(results):
    """Record, profit and return on investment. ROI is None when nothing was risked."""
    record, profit, risked = [0, 0, 0], 0, 0
    for result in results:
        record[("won", "lost", "push").index(result["state"])] += 1
        profit += result["profit"]
        risked += result["risked"]
    return {"record": record, "profit": round(profit, 2),
            "roi": round(100 * profit / risked, 1) if risked else None}


def starting_totals(config):
    """(record, profit, league -> its own) from before the plugin was used."""
    leagues, rows = {}, config.get("starting_leagues")
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or (row.get("league") or "nfl") not in LEAGUES:
            continue
        record = [max(0, int(number(row.get(name)) or 0))
                  for name in ("wins", "losses", "pushes")]
        profit = number(row.get("profit")) or 0
        if not any(record) and not profit:
            continue  # a row that was added but not filled in
        start = leagues.setdefault(row.get("league") or "nfl",
                                   {"record": [0, 0, 0], "profit": 0})
        start["record"] = [a + b for a, b in zip(start["record"], record)]
        start["profit"] += profit
    record = [int(number(config.get(name)) or 0) for name in
              ("starting_wins", "starting_losses", "starting_pushes")]
    profit = number(config.get("starting_profit")) or 0
    # The overall numbers include the leagues. Left at 0, the leagues are added up.
    if not any(record):
        record = [sum(column) for column in zip(
            [0, 0, 0], *(start["record"] for start in leagues.values()))]
    if not profit:
        profit = round(sum(start["profit"] for start in leagues.values()), 2)
    return record, profit, leagues


def read_saved(path):
    """The saved bets, for a program that only looks. ValueError if they can't be used."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        History._check(data)
    except FileNotFoundError:
        return []  # nothing has been followed yet
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise ValueError("the bet history can't be read") from None
    return data["bets"]


def make_result(legs, card):
    leagues = {leg["league"] for leg in legs}
    return {"state": card["state"], "profit": card["profit"] or 0,  # no stake: no profit
            "risked": 0 if card["bonus"] else card["stake"],
            "day": max(leg["day"] for leg in legs),
            "league": leagues.pop() if len(leagues) == 1 else "mixed",
            "kind": legs[0]["bet_type"] if len(legs) == 1 else "parlay"}


# -- the saved bets --------------------------------------------------------

class History:

    def __init__(self, path, logger):
        """path None keeps everything in memory, for previews and tests."""
        self.path = Path(path) if path else None
        self.logger = logger
        self.lock = threading.RLock()  # update() and a settings save may overlap
        self.bets, self.replaced = [], []
        self.pending = False   # the file could not be read or written; try again
        self._loaded = False
        self._stamp = None     # what the file looked like when last read or written
        self._saved = None     # its text, so that nothing is written without a change
        self._warned = False

    def results(self):
        with self.lock:
            return [bet["result"] for bet in self.bets if bet["result"]]

    def sync(self, tickets, cards, today):
        """Take in the table and how each bet stands. Returns a saved bet per ticket."""
        with self.lock:
            readable = self._refresh()
            bets = self._match(tickets, today)
            for bet, card in zip(bets, cards):
                self._grade(bet, card)
            if readable:
                self._save()
            return bets

    def _match(self, tickets, today):
        here = [bet for bet in self.bets if bet["in_table"]]
        gone = [bet for bet in self.bets if not bet["in_table"]]
        found = [None] * len(tickets)
        used = set()

        def link(i, bet):
            found[i] = bet
            used.add(id(bet))
            bet["in_table"] = True

        # 1. Rows that did not change, then deleted bets that came back as they were.
        for pool, part in ((here, "rows"), (here, "legs"), (gone, "legs"), (gone, "rows")):
            waiting = {}
            for bet in pool:
                if id(bet) not in used:
                    waiting.setdefault(_key(bet[part]), []).append(bet)
            for i, legs in enumerate(tickets):
                if found[i] is None and waiting.get(_key(legs)):
                    bet = waiting[_key(legs)].pop(0)
                    link(i, bet)
                    if part == "legs":
                        bet.update(rows=legs, frozen=False)

        # 2. Edited rows: the most alike first, then the nearest in the table.
        # Counted from the end, because new rows are added at the top.
        shift = len(tickets) - len(here)
        pairs = [(-_likeness(bet["rows"], legs), abs(i - j - shift), j, i)
                 for i, legs in enumerate(tickets) if found[i] is None
                 for j, bet in enumerate(here) if id(bet) not in used
                 and is_edit(bet["rows"], legs, bool(bet["result"]), today)]
        for _, _, j, i in sorted(pairs):
            if found[i] is None and id(here[j]) not in used:
                link(i, here[j])
                self._edit(here[j], tickets[i])

        # 3. Rows that joined or left a parlay.
        for bet in here:
            if id(bet) in used:
                continue
            picks = _picks(bet["rows"])
            inside = [i for i, legs in enumerate(tickets)
                      if found[i] is None and not _picks(legs) - picks]
            around = next((i for i, legs in enumerate(tickets)
                           if (found[i] is None or found[i].get("grew"))
                           and len(legs) > len(bet["rows"]) and not picks - _picks(legs)), None)
            if around is not None:
                if found[around] is None:
                    link(around, bet)
                    self._edit(bet, tickets[around])
                    bet["grew"] = True
                else:  # a second single that is now a leg of the same parlay
                    self._replace(bet)
                    bet["result"] = None
            elif inside:
                link(inside[0], bet)
                covered = sum((_picks(tickets[i]) for i in inside), Counter())
                if bet["result"] and picks - covered:
                    bet.update(rows=tickets[inside[0]], frozen=True)  # being cleared
                else:
                    self._edit(bet, tickets[inside[0]])

        for i, legs in enumerate(tickets):
            if found[i] is None:
                found[i] = {"legs": legs, "rows": legs, "in_table": True, "frozen": False,
                            "stale": False, "result": None}
                used.add(id(found[i]))
        for bet in self.bets:
            bet.pop("grew", None)
            if id(bet) not in used:
                bet["in_table"] = False
        self.bets = ([bet for bet in self.bets if not bet["in_table"] and bet["result"]]
                     + found)
        return found

    def _edit(self, bet, legs):
        bet["rows"] = legs
        if bet["frozen"]:
            return
        self._replace(bet)
        bet.update(legs=legs, stale=bool(bet["result"]))

    def _replace(self, bet):
        if bet["result"] and not bet["stale"]:
            self.replaced.append({"legs": bet["legs"], "result": bet["result"],
                                  "replaced_at": datetime.now(timezone.utc).isoformat(
                                      timespec="seconds")})
            del self.replaced[:-MAX_REPLACED]

    def _grade(self, bet, card):
        if bet["frozen"]:
            return
        if not card["open"]:
            if not bet["result"] or "settled_at" not in bet:
                bet["settled_at"] = _settled_by(bet["legs"])
            bet.update(result=make_result(bet["legs"], card), stale=False)
        elif bet["result"] and card["known" if bet["stale"] else "found"]:
            # Really open again. Scores that are merely missing don't count as that.
            self._replace(bet)
            bet.update(result=None, stale=False)

    # -- the file ----------------------------------------------------------

    def _look(self):
        try:
            info = self.path.stat()
        except FileNotFoundError:
            return None
        return info.st_mtime_ns, info.st_size, info.st_ino

    def _warn(self, message, *args):
        """Once, until it works again. Never put a bet in a log line."""
        self.pending = True
        if not self._warned:
            self._warned = True
            self.logger.warning(message, *args)

    def _refresh(self):
        """Read the file if it is new to us. False when it must not be written."""
        if self.path is None:
            return True
        try:
            stamp = self._look()
            if self._loaded and stamp == self._stamp:
                return True
            if stamp is None:
                if self._loaded:
                    self.logger.warning("The bet history file was removed: starting a new one")
                    self.bets, self.replaced = [], []
                self._loaded, self._stamp, self._saved = True, None, None
                return True
            text = self.path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            text = ""
        except OSError as error:
            self._warn("Can't read the bet history, will try again: %s", error)
            return False
        try:
            data = json.loads(text)
            self._check(data)
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            return self._move_aside()
        self.bets, self.replaced = data["bets"], data["replaced"]
        self._loaded, self._stamp, self._saved = True, stamp, text
        return True

    @staticmethod
    def _check(data):
        """Raises unless this is a history file that this version can use."""
        if data["schema_version"] != SCHEMA_VERSION:
            raise ValueError("another version")
        if not isinstance(data["replaced"], list) or not isinstance(data["bets"], list):
            raise ValueError("not a list")
        for bet in data["bets"]:
            if not bet["legs"] or not bet["rows"]:
                raise ValueError("no rows")
            hash(_key(bet["legs"]) + _key(bet["rows"]))
            for name in ("in_table", "frozen", "stale"):
                if not isinstance(bet[name], bool):
                    raise ValueError(name)
            result = bet["result"]
            if result is not None:
                tally([result])
                in_period(result, "today", date.min)
                hash((result["league"], result["kind"]))

    def _move_aside(self):
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        aside = self.path.with_name(f"{self.path.name}.unreadable-{stamp}")
        try:
            os.replace(self.path, aside)
        except OSError as error:
            self._warn("The bet history is unreadable and can't be moved aside: %s", error)
            return False
        self.logger.error("The bet history was unreadable. It was kept as %s", aside)
        # What is in memory, if anything, is still good and gets written again.
        self._loaded, self._stamp, self._saved = True, None, None
        return True

    def _save(self):
        if self.path is None:
            return
        text = json.dumps({"schema_version": SCHEMA_VERSION, "bets": self.bets,
                           "replaced": self.replaced}, indent=1)
        if text == self._saved:
            self.pending = self._warned = False
            return
        try:
            self._write(text)
            self._stamp = self._look()
        except OSError as error:
            self._warn("Can't save the bet history, will try again: %s", error)
            return
        self._saved = text
        self.pending = self._warned = False

    def _write(self, text):
        """Write a temporary file, then rename it, so a power cut can't leave half a file."""
        folder = self.path.parent
        new = [path for path in (folder, *folder.parents) if not path.exists()]
        folder.mkdir(parents=True, exist_ok=True)
        for path in new:
            self._share(path, 0o775)
        handle, name = tempfile.mkstemp(dir=folder, prefix=f".{self.path.name}.")
        try:
            with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as file:
                file.write(text)
                file.flush()
                os.fsync(file.fileno())
            self._share(name, 0o644)
            os.replace(name, self.path)
        except BaseException:
            try:
                os.unlink(name)
            except OSError:
                pass
            raise

    def _share(self, path, mode):
        """The display runs as root and the web page doesn't. Give what we make to the
        owner of the LEDMatrix folder, so that restoring a backup can replace it."""
        try:
            os.chmod(path, mode)
            if hasattr(os, "geteuid") and os.geteuid() == 0:
                # <root>/assets/plugins/<plugin id>/uploads/history.json
                root = self.path.parents[4].stat()
                os.chown(path, root.st_uid, root.st_gid)
        except (OSError, IndexError):
            pass
