"""Bet Tracker -- bets you type in, followed with live scores from ESPN.

update() fetches scores and publishes one finished list of cards.
display() only draws them, one after another, and returns False with no bets.
It never contacts a sportsbook.
"""

import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from src.adaptive_layout import LADDER_GRID
from src.common.api_helper import APIHelper
from src.plugin_system import base_plugin
from src.plugin_system.base_plugin import BasePlugin

from bet_tracker_grading import (
    GAME_TOTALS, LEAGUES, NO_SCORE, OPEN_STATES, combine, find_game, judge, leg_label,
    part_points, profit, slim_events, win_amount,
)
from bet_tracker_history import PERIODS, History, in_period, settled_time, tally
from bet_tracker_logos import Logos, team_key

SCOREBOARD_URL = "https://site.api.espn.com/apis/site/v2/sports/{}/{}/scoreboard"
CACHE_SECONDS = 400 * 86400  # finished games do not change
RETRY_SECONDS = 60           # after a failed fetch
SLOW_SECONDS = 6 * 3600      # a past day whose game is missing or was postponed
MAX_FETCHES = 12             # per update, so a long table fills in over a few
LEG_SECONDS = 3
SCREENS = ("live", "upcoming", "settled", "summary", "breakdown")  # each has its own timer
OTHER_TURN_SECONDS = 3       # this long without drawing, and another plugin was up
HISTORY_RETRY = 300          # after the history file could not be read or written

GREEN, RED, AMBER = (0, 220, 70), (255, 50, 40), (255, 180, 0)
WHITE, GREY, BLUE = (255, 255, 255), (150, 150, 150), (70, 160, 255)
COLORS = {"won": GREEN, "winning": GREEN, "lost": RED, "losing": RED,
          "even": AMBER, "check": AMBER, "push": GREY, "upcoming": BLUE}
# In the smallest letters a thick 8 reads as a 3.
BOLD_LADDER = tuple(step for step in LADDER_GRID if step.family not in ("4x6", "tom-thumb"))
ORDER = {"winning": 0, "losing": 0, "even": 0, "check": 1, "upcoming": 2}

PERIOD_LABELS = {"today": "TODAY", "week": "WEEK", "month": "MONTH", "year": "YEAR",
                 "all": "ALL TIME"}
GROUP_LABELS = {"laliga": "LALIGA", "bundesliga": "BUND", "mixed": "MIXED",
                "moneyline": "ML", "team_over": "TT O", "team_under": "TT U"}  # the others are their own name in capitals
SHORT_LABELS = {"ALL TIME": "ALL", "NCAAF": "CFB", "NCAAM": "CBB", "WNBA": "WNB",
                "LALIGA": "LIG", "SERIEA": "SEA", "BUND": "BUN", "LIGUE1": "LI1",
                "SPREAD": "SPR", "OVER": "OVR", "UNDER": "UND", "DRAW": "DRW",
                "PARLAY": "PAR", "MIXED": "MIX"}  # for panels 64 wide


def number(value):
    """A number from the settings, or None when the box was left empty."""
    if value is None or isinstance(value, bool) or value == "":
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if abs(value) < 1e9 else None  # also drops NaN and infinity


def money(amount, sign=False):
    text = f"{abs(amount):,.2f}".removesuffix(".00")
    lead = "-" if amount < 0 else "+" if sign and amount > 0 else ""
    return f"{lead}${text}"


def short_money(amount):
    """Whole dollars without a plus, or thousands, where there is little room."""
    amount = round(amount)
    if abs(amount) < 1000:
        return money(amount)
    return f"{'-' if amount < 0 else ''}${abs(amount) / 1000:.1f}k"


def thick_pixels(font, letter):
    """Where to draw a letter with strokes one pixel wider, from its origin's top left.

    A gap of one pixel stays open, because a small 0 or 8 would turn into a block.
    """
    font.load_char(letter)
    glyph, bitmap = font.glyph, font.glyph.bitmap
    thin = {(x, y) for y in range(bitmap.rows) for x in range(bitmap.width)
            if (bitmap.buffer[y * bitmap.pitch + x // 8] >> (7 - x % 8) & 1
                if bitmap.pixel_mode == 1 else bitmap.buffer[y * bitmap.pitch + x] > 127)}
    thick = thin | {(x + 1, y) for x, y in thin if (x + 2, y) not in thin}
    down = (font.size.ascender >> 6) - glyph.bitmap_top
    return [(x + glyph.bitmap_left, y + down) for x, y in thick]


def percent(value):
    if value == 0:
        return "0%"
    return f"{value:+.0f}%" if abs(value) >= 10 else f"{value:+.1f}%"


def is_preview(cache_manager):
    return type(cache_manager).__module__.startswith("src.plugin_system.testing")


def matrix_root():
    return Path(base_plugin.__file__).resolve().parents[2]


def history_path(plugin_id, cache_manager):
    """The history file, or None in a preview.

    The web page's layout editor and the developer tools run plugins too, on made-up
    bets, and hand them a stand-in from the core's testing package. Those bets must
    not end up in the real history.
    """
    if is_preview(cache_manager):
        return None
    return matrix_root() / "assets" / "plugins" / plugin_id / "uploads" / "history.json"


class BetTrackerPlugin(BasePlugin):

    def __init__(self, plugin_id, config, display_manager, cache_manager, plugin_manager):
        super().__init__(plugin_id, config, display_manager, cache_manager, plugin_manager)
        self.api = APIHelper(default_timeout=10, max_retries=2, logger=self.logger)
        self.days = {}    # (league, "YYYY-MM-DD") -> {"fetched": time, "events": [...]}
        self.failed = {}  # the same key -> when its last fetch failed
        self.history = History(history_path(plugin_id, cache_manager), self.logger)
        self.logos = Logos(matrix_root(), plugin_id, not is_preview(cache_manager), self.logger)
        self.data = None  # {"cards": [...], "live": bool}; replaced whole
        self._index = 0
        self._card_started = None
        self._card_shown = 0  # seconds, as of the last draw: other plugins' turns don't count
        self._lead = None     # a live card shown before the turn goes on where it left off
        self._last_lead = -1
        self._last_drawn = float("-inf")
        self._next_expiry = None  # when the next settled bet leaves the panel, if in hours
        self._canvas = None   # what the last frame was drawn on
        self._load_config()

    # -- settings ----------------------------------------------------------

    def _load_config(self):
        """Read every setting here, so a save in the web UI applies them all."""
        get = self.config.get
        self.hide_amounts = bool(get("hide_amounts", False))
        self.show_logos = bool(get("show_logos", True))
        self.bold = get("text_thickness", "normal") == "bold"
        self.brightness = self._percent(get("text_brightness"), 100)
        self.grey_brightness = self._percent(get("amount_brightness"), 60)
        self.show_summary = bool(get("show_summary", True))
        chosen = get("summary_periods", ["all"])
        chosen = chosen if isinstance(chosen, list) else []
        self.periods = [name for name in PERIODS if name in chosen] or ["all"]
        self.show_roi = bool(get("show_roi", False))
        self.show_leagues = bool(get("show_league_breakdown", False))
        self.show_types = bool(get("show_bet_type_breakdown", False))
        self.start_record = [int(number(get(name)) or 0) for name in
                             ("starting_wins", "starting_losses", "starting_pushes")]
        self.start_profit = number(get("starting_profit")) or 0
        self.start_leagues = self._read_start(get("starting_leagues", []))
        # The overall numbers include the leagues. Left at 0, the leagues are added up.
        if not any(self.start_record):
            self.start_record = [sum(column) for column in zip(
                [0, 0, 0], *(start["record"] for start in self.start_leagues.values()))]
        if not self.start_profit:
            self.start_profit = round(sum(
                start["profit"] for start in self.start_leagues.values()), 2)
        self.settled_days = int(get("settled_days", 1))  # or hours
        self.settled_hours = get("settled_unit", "days") == "hours"
        self.seconds_per_bet = int(get("seconds_per_bet", 6))
        # Left empty, a screen's own timer follows seconds_per_bet.
        self.seconds = {screen: int(number(get(f"{screen}_seconds")) or self.seconds_per_bet)
                        for screen in SCREENS}
        self.max_duration = int(get("max_duration", 90))
        self.take_turns = get("live_priority_style", "turns") != "hold"
        self.live_update_interval = int(get("live_update_interval", 60))
        self.update_interval = int(get("update_interval", 1800))
        self.tickets = self._read_tickets(get("bets", []))

    @staticmethod
    def _percent(value, default):
        value = number(value)
        return min(100, max(10, default if value is None else value)) / 100

    @staticmethod
    def _read_start(rows):
        """league -> its record and profit from before the plugin was used."""
        leagues = {}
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
        return leagues

    def _read_tickets(self, rows):
        """The table as a list of bets, each a list of legs. Parlay rows are joined."""
        tickets, parlays = [], {}
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            bet_type = row.get("bet_type") or "moneyline"
            team, opponent = (str(row.get(name) or "").strip() for name in ("team", "opponent"))
            if bet_type not in GAME_TOTALS:
                opponent = ""  # left over from before the bet was changed; its box is hidden
            elif not team:
                team, opponent = opponent, ""
            if not team:
                continue
            league = row.get("league") or "nfl"
            if league not in LEAGUES:
                continue
            day = str(row.get("game_date") or "").strip()
            try:
                date.fromisoformat(day)
            except ValueError:
                day = ""
            leg = {"league": league, "day": day, "team": team, "opponent": opponent,
                   "period": row.get("period") or "game",
                   "bet_type": bet_type,
                   "line": number(row.get("line")), "odds": number(row.get("odds")),
                   "stake": number(row.get("stake")), "payout": number(row.get("payout")),
                   "bonus": bool(row.get("bonus_bet", False)),
                   "result": row.get("result") or "auto",
                   "game_number": int(number(row.get("game_number")) or 1)}
            name = str(row.get("parlay") or "").strip().casefold()
            if name in parlays:
                parlays[name].append(leg)
                continue
            legs = [leg]
            tickets.append(legs)
            if name:
                parlays[name] = legs
        return tickets

    def on_config_change(self, new_config):
        """The core calls this on save; it does not reload the plugin."""
        super().on_config_change(new_config)
        self._load_config()
        self._index, self._card_started, self._lead = 0, None, None
        self._publish()  # new rows appear now; their scores follow in update()

    # -- data --------------------------------------------------------------

    def _zone(self):
        try:
            return ZoneInfo(self.global_config.get("timezone") or "UTC")
        except (KeyError, ValueError, OSError, AttributeError):
            return timezone.utc

    def _cache_key(self, key):
        return f"{self.plugin_id}_{key[0]}_{key[1]}"

    def _due(self, now):
        """When each day of games must next be fetched. Finished days are left out."""
        today = datetime.fromtimestamp(now, self._zone()).date()
        due = {}
        for legs in self.tickets:
            for leg in legs:
                if not leg["day"] or leg["result"] != "auto" or self._payout(legs) is not None:
                    continue
                key = (leg["league"], leg["day"])
                stored = self.days.get(key)
                if stored is None:
                    wait_from, wait = self.failed.get(key, 0), RETRY_SECONDS
                else:
                    wait_from = stored["fetched"]
                    wait = self._wait(leg, stored, now, today)
                    if wait is None:
                        continue
                    wait_from = max(wait_from, self.failed.get(key, 0))
                due[key] = min(due.get(key, float("inf")), wait_from + wait)
        return due

    def _wait(self, leg, stored, now, today):
        """Seconds a stored day stays good for this leg; None once the game is final."""
        event, _, _ = find_game(stored["events"], leg["league"], leg["team"],
                                leg["game_number"], leg["opponent"])
        if event and leg["period"] != "game" and "periods" not in event["home"]:
            return 0  # stored by a version before 1.5, which left these out
        if event and event["state"] == "post" and event["completed"]:
            return None
        if event is None or event["state"] == "post":
            recent = date.fromisoformat(leg["day"]) >= today - timedelta(days=1)
            return self.update_interval if recent else SLOW_SECONDS
        if event["state"] == "in":
            return self.live_update_interval
        start = self._start(event)
        if start is None:
            return self.update_interval
        until = start.timestamp() - stored["fetched"]
        return max(self.live_update_interval, min(self.update_interval, until))

    def get_update_interval(self):
        now = time.time()
        waits = [3600] + [when - now for when in self._due(now).values()]
        if self.history.pending:
            waits.append(HISTORY_RETRY)
        if self.show_logos and self.logos.missing():
            waits.append(0)
        if self._next_expiry is not None:
            waits.append(self._next_expiry - now + 1)
        if self.periods != ["all"]:  # "today" has to end at midnight
            zone = self._zone()
            tomorrow = datetime.fromtimestamp(now, zone).date() + timedelta(days=1)
            midnight = datetime.combine(tomorrow, datetime.min.time(), zone)
            waits.append(midnight.timestamp() - now + 1)
        return max(5, min(waits))

    def update(self):
        now = time.time()
        for key in self._due(now):
            if key not in self.days:
                stored = self.cache_manager.get(self._cache_key(key), max_age=CACHE_SECONDS)
                if isinstance(stored, dict) and "events" in stored and "fetched" in stored:
                    self.days[key] = stored
        due = sorted((when, key) for key, when in self._due(now).items() if when <= now)
        for _, key in due[:MAX_FETCHES]:
            self._fetch(key)
        wanted = {(leg["league"], leg["day"]) for legs in self.tickets for leg in legs}
        self.days = {key: day for key, day in self.days.items() if key in wanted}
        self._publish()
        if self.show_logos:
            self.logos.load()

    def _fetch(self, key):
        sport, league, extra = LEAGUES[key[0]]
        payload = self.api.get(SCOREBOARD_URL.format(sport, league), params={
            "dates": key[1].replace("-", ""), "limit": 400, **extra})  # logs its own errors
        events = slim_events(payload)
        if events is None:
            self.failed[key] = time.time()
            return
        self.failed.pop(key, None)
        self.days[key] = {"fetched": time.time(), "events": events}
        self.cache_manager.set(self._cache_key(key), self.days[key])

    @staticmethod
    def _start(event):
        try:
            return datetime.fromisoformat(event["start"].replace("Z", "+00:00"))
        except ValueError:
            return None

    # -- turning bets into cards -------------------------------------------

    def _publish(self):
        with self.history.lock:  # update() and a settings save may overlap
            today = datetime.now(self._zone()).date()
            tickets, cards, at_risk, open_bets = self.tickets, [], 0, 0
            now, expiries = time.time(), []
            graded = [self._card(legs) for legs in tickets]
            saved = self.history.sync(tickets, graded, today)
            for legs, card, bet in zip(tickets, graded, saved):
                result = bet["result"]
                if result and (card["open"] or bet["frozen"]):
                    # Its scores are missing, or some of its rows were deleted.
                    card.update(state=result["state"], profit=result["profit"], open=False)
                if card["open"]:
                    open_bets += 1
                    at_risk += 0 if card["bonus"] else card["stake"]
                days = [leg["day"] for leg in legs if leg["day"]]
                if card["open"]:
                    fresh = True
                elif self.settled_hours:
                    expiry = settled_time(bet) + self.settled_days * 3600
                    fresh = now < expiry
                    if fresh:
                        expiries.append(expiry)
                else:
                    fresh = not days or (
                        today - date.fromisoformat(max(days))).days <= self.settled_days
                if fresh:
                    cards.append(card)
            self._next_expiry = min(expiries, default=None)
            cards.sort(key=lambda card: (ORDER.get(card["state"], 3), card["when"]))
            results = self.history.results()
            if self.show_summary and (tickets or results or any(self.start_record)
                                      or self.start_profit):
                cards += self._summaries(results, today, open_bets, at_risk)
            if self.show_leagues:
                cards += self._breakdown(results, "league")
            if self.show_types:
                cards += self._breakdown(results, "kind")
            self.logos.want([team for card in cards for leg in card["legs"]
                             for team in leg["teams"]])
            live = any(leg["live"] for card in cards for leg in card["legs"])
            self.data = {"cards": cards, "live": live} if cards else None

    def _summaries(self, results, today, open_bets, at_risk):
        """One card per chosen period. Alone, all time looks as it did in 1.0."""
        cards = []
        plain = self.periods == ["all"] and not self.show_roi
        for period in self.periods:
            sums = tally([r for r in results if in_period(r, period, today)])
            record, total = sums["record"], sums["profit"]
            if period == "all":
                record = [a + b for a, b in zip(record, self.start_record)]
                total = round(total + self.start_profit, 2)
            cards.append({"summary": True, "period": period, "plain": plain,
                          "open_bets": open_bets, "at_risk": at_risk, "total": total,
                          "record": record, "roi": sums["roi"], "legs": []})
        return cards

    def _breakdown(self, results, field):
        """Cards listing each league or bet type, all time, the most bets first."""
        starts = self.start_leagues if field == "league" else {}
        groups = {name: [] for name in starts}
        for result in results:
            groups.setdefault(result[field], []).append(result)
        rows = []
        for name, group in sorted(groups.items()):
            row = {"label": GROUP_LABELS.get(name, name.upper()), **tally(group)}
            if name in starts:
                row["record"] = [a + b for a, b in zip(row["record"], starts[name]["record"])]
                row["profit"] = round(row["profit"] + starts[name]["profit"], 2)
                row["no_money"] = not group and not starts[name]["profit"]  # never entered
            rows.append(row)
        rows.sort(key=lambda row: -sum(row["record"]))
        size = max(2, min(6, self.display_manager.height // 10))
        if len(rows) <= size:
            size = max(1, len(rows))  # one card: use the whole height
        return [{"breakdown": field, "rows": rows[i:i + size], "size": size, "legs": []}
                for i in range(0, len(rows), size)]

    @staticmethod
    def _payout(legs):
        return next((leg["payout"] for leg in legs if leg["payout"] is not None), None)

    def _card(self, legs):
        views = [self._leg_view(leg) for leg in legs]
        priced = next((leg for leg in legs if leg["stake"] is not None), legs[0])
        stake, odds = priced["stake"] or 0, priced["odds"]
        payout = self._payout(legs)
        state = combine([view["state"] for view in views])
        note = next((v["note"] for v in views if v["state"] == "check"), "")
        if state == "check" and not note:
            note = "Add the payout"  # a parlay that won with a pushed leg
        made = profit(state, stake, odds, priced["bonus"], payout)
        if payout is not None:
            state = "won" if made > 0 else "lost" if made < 0 else "push"
        elif stake and win_amount(stake, odds) is None and state not in ("lost", "push"):
            state, note, made = "check", "Check the odds", None
        return {"state": state, "open": state not in ("won", "lost", "push"), "note": note,
                "legs": views, "stake": stake, "to_win": win_amount(stake, odds),
                "odds": odds, "bonus": priced["bonus"], "profit": made,
                "known": all(view["known"] for view in views),
                "found": all(view["found"] for view in views),
                "when": min(view["when"] for view in views)}

    def _leg_view(self, leg):
        view = {"label": leg_label(leg), "state": leg["result"], "note": "", "live": False,
                "score": "", "points": "", "teams": [], "clock": "", "when": leg["day"] or "9"}
        manual = leg["result"] != "auto"
        stored = self.days.get((leg["league"], leg["day"]))
        # known: this state is not just a missing score. found: nor a missing game.
        view["known"] = view["found"] = manual or not leg["day"]
        if not leg["day"]:
            if not manual:
                view.update(state="check", note="Add the date")
            return view
        if stored is None:
            if not manual:
                view.update(state="upcoming", clock=self._short_date(leg["day"]))
            return view
        event, where, reason = find_game(stored["events"], leg["league"], leg["team"],
                                         leg["game_number"], leg["opponent"])
        view["known"], view["found"] = True, manual or event is not None
        if event is None:
            if not manual:
                view.update(state="check", note=reason)
            return view
        away, home = event["away"], event["home"]
        view["label"] = leg_label(leg, event[where]["abbr"])
        view["teams"] = [(leg["league"], away), (leg["league"], home)]
        view["when"] = event["start"] or leg["day"]
        if event["state"] == "pre":
            view["score"] = f"{away['abbr']} @ {home['abbr']}"
            view["clock"] = self._kickoff(event, leg["day"])
        else:
            state, _ = judge(leg, event, where)
            points = part_points(leg, event)
            if points is None or state == "upcoming":  # its period hasn't started
                points = away["score"], home["score"]
            view["score"] = f"{away['abbr']} {points[0]} {home['abbr']} {points[1]}"
            view["points"] = f"{points[0]}-{points[1]}"
            # "4:12 - 3rd" reads faster as "3rd 4:12"
            view["clock"] = " ".join(reversed(event["detail"].split(" - ", 1)))
        if not manual:
            view["state"], view["note"] = judge(leg, event, where)
            view["live"] = (event["state"] == "in" and view["state"] in OPEN_STATES
                            and view["state"] != "check")
            if view["note"] == NO_SCORE:  # a missing score, as when there is no answer
                view["known"] = view["found"] = False
        return view

    @staticmethod
    def _short_date(day):
        day = date.fromisoformat(day)
        return f"{day:%b} {day.day}"

    def _kickoff(self, event, day):
        start = self._start(event)
        if start is None or not event["time_known"]:
            return f"{self._short_date(day)} TBD"
        start = start.astimezone(self._zone())
        clock = f"{start.hour % 12 or 12}:{start:%M}{'a' if start.hour < 12 else 'p'}"
        days = (start.date() - datetime.now(self._zone()).date()).days
        if days == 0:
            return clock
        return f"{start:%a} {clock}" if 0 < days < 7 else f"{start:%b} {start.day} {clock}"

    # -- taking turns ------------------------------------------------------

    def has_live_content(self):
        data = self.data
        live = bool(data and data["live"])
        if not live or not self.take_turns or not self.has_live_priority():
            return live
        return self._my_turn()

    def _my_turn(self):
        """Whether live bets may take the panel now: once another plugin has had it.

        The core holds the panel for a plugin for as long as this is True, and asks
        in the middle of other plugins' screens too. Taking over there would cut a
        screen short and show it again from the start, maybe forever. The core
        doesn't say when it is asking, so this looks at which of its methods asks.
        Anyone else gets the plain answer.
        """
        callers, frame = [], sys._getframe(2)
        while frame and len(callers) < 4:
            callers.append(frame.f_code.co_name)
            frame = frame.f_back
        if callers[0] in ("_still_live", "run"):  # our turn is over: hold the panel?
            self._last_drawn = time.monotonic()
            return False
        if callers[0] != "_collect_live_modes":
            return True
        if "_scan_for_takeover" in callers or callers.count("_check_live_priority") > 1:
            return False  # in the middle of a screen, or of the Vegas ticker
        return time.monotonic() - self._last_drawn >= OTHER_TURN_SECONDS

    @staticmethod
    def _screen(card):
        """Which of SCREENS a card is, or None for a bet that needs attention."""
        if card.get("summary"):
            return "summary"
        if card.get("breakdown"):
            return "breakdown"
        if not card["open"]:
            return "settled"
        if any(leg["live"] for leg in card["legs"]):
            return "live"
        return None if card["state"] == "check" else "upcoming"

    def _seconds(self, card):
        seconds = self.seconds.get(self._screen(card), self.seconds_per_bet)
        return max(seconds, LEG_SECONDS * len(card["legs"]))

    def _was_seen(self, card):
        """Whether a card the last turn ended on was up for at least half its time."""
        return self._card_shown >= min(self._seconds(card), self._turn_seconds()) / 2

    def _turn_seconds(self):
        """The longest a turn can be: a time on the Rotation page replaces max_duration."""
        try:
            chosen = number(self.global_config["display"]["display_durations"]["bet_tracker"])
        except (AttributeError, KeyError, TypeError):
            chosen = None
        return chosen if chosen and chosen > 0 else self.max_duration

    def get_display_duration(self):
        data = self.data
        total = sum(self._seconds(card) for card in data["cards"]) if data else 0
        return max(1, min(self.max_duration, total))

    def display(self, force_clear=False):
        data = self.data
        if data is None:
            return False  # the rotation moves on instead of showing a blank panel
        cards, now = data["cards"], time.monotonic()
        # The core asks to clear only on a turn's first frame, and skips that frame
        # while update() runs. The canvas is then still another plugin's, and may not
        # be the one display_manager.draw draws on: only the logos would show, on top
        # of that plugin's screen.
        if force_clear or self.display_manager.image is not self._canvas:
            self.display_manager.clear()
            self._canvas = self.display_manager.image
            held_up = False  # whether the last turn's first card left no time for the next
            if self._card_started is not None:
                # Everything fits in a turn: start over. If not, carry on, and repeat
                # a card that had only just come up when the turn ended.
                if sum(self._seconds(card) for card in cards) <= self._turn_seconds():
                    self._index = 0
                elif self._lead is not None:
                    held_up = True
                elif self._was_seen(cards[self._index % len(cards)]):
                    self._index += 1
                else:
                    held_up = True
            self._card_started = now
            self._lead = None if held_up else self._pick_lead(cards)
        elif self._card_started is None:
            self._card_started = now
        elif now - self._card_started >= self._seconds(self._current(cards)):
            if self._lead is None:
                self._index += 1
            self._lead = None
            self._card_started = now
        self._index %= len(cards)
        self._card_shown = now - self._card_started
        self._last_drawn = now
        self._draw_card(self._current(cards), self._card_shown)
        self.display_manager.update_display()
        return True

    def _current(self, cards):
        return cards[(self._index if self._lead is None else self._lead) % len(cards)]

    def _pick_lead(self, cards):
        """The live card to start a turn with, when the turn would start with another."""
        if not (self.take_turns and self.has_live_priority()):
            return None
        live = [i for i, card in enumerate(cards) if self._screen(card) == "live"]
        if not live or self._index % len(cards) in live:
            return None
        self._last_lead = next((i for i in live if i > self._last_lead), live[0])
        return self._last_lead

    def get_vegas_content(self):
        data = self.data
        if data is None:
            return None
        images = []
        for card in data["cards"]:
            for leg in range(max(1, len(card["legs"]))):
                with self.display_manager.offscreen() as surface:
                    self._draw_card(card, leg * LEG_SECONDS)
                    images.append(surface.image.copy())
        return images

    # -- drawing -----------------------------------------------------------

    def _draw_card(self, card, elapsed):
        width, height = self.display_manager.width, self.display_manager.height
        draw = self.display_manager.draw
        draw.rectangle((0, 0, width - 1, height - 1), fill=(0, 0, 0))
        if card.get("summary"):
            self._draw_summary(card)
            return
        if card.get("breakdown"):
            self._draw_breakdown(card)
            return

        color = COLORS[card["state"]]
        bar = max(2, height // 16)
        draw.rectangle((0, 0, bar - 1, height - 1), fill=color)
        box = self.layout.bounds.inset(1)
        box = box.right_col(box.w - bar - 1)
        legs = card["legs"]
        leg = legs[int(elapsed // LEG_SECONDS) % len(legs)]
        logos = self._leg_logos(leg)
        if logos and height >= 48:
            self._draw_logos_above(card, leg, logos, box, color)
            return
        if logos and width >= 96:
            box = self._draw_logos_beside(logos, box)
            if box.w < 96:
                self._draw_between(card, leg, box, color)
                return
        parlay = len(legs) > 1
        tall = height >= 48

        if parlay:
            odds = f" {card['odds']:+.0f}" if card["odds"] else ""
            title = f"{len(legs)}-LEG{odds}"
        else:
            title = leg["label"]
        settled = {"won": "WON", "lost": "LOST", "push": "PUSH"}.get(card["state"])
        status = settled or (leg["clock"] if not parlay else f"{self._hits(legs)}/{len(legs)}")
        middle = f"{leg['label']} {leg['clock']}" if parlay else leg["score"]
        middle_color = COLORS[leg["state"]] if parlay else WHITE
        note = card["note"] if card["state"] == "check" else leg["note"] if not settled else ""
        cash = self._cash(card, width >= 96)
        narrow = width < 96
        if parlay and not self._fits(box, middle, *([note] if note and not (tall or narrow) else [])):
            middle = leg["label"]  # its line matters more than the clock

        if tall:
            top, mid, low, last = box.split_v(4, 3, 3, 3, gap=1)
            self._pair(top, title, "", WHITE, WHITE)
            self._pair(mid, middle, "", middle_color, WHITE)
            if parlay and not note:
                self._leg_blocks(low, legs)
            else:
                if note == status or note and not self._fits(low, status, note):
                    status = ""
                self._pair(low, status, note, color, color)
            self._pair(last, cash or (status if parlay else ""), "", GREY, GREY)
            return
        top, mid, low = box.split_v(4, 3, 3, gap=1)
        if narrow:
            self._pair(top, title, "", WHITE, WHITE)
            self._pair(mid, middle or note, "", middle_color, WHITE)
            if card["state"] == "check" and middle:
                self._pair(low, note, "", color, color)
            else:
                self._pair(low, status, cash if len(status) < 6 else "", color, GREY)
            return
        self._pair(top, title, status, WHITE, color)
        self._pair(mid, middle, note, middle_color, middle_color if parlay else color)
        if parlay:
            left, right = low.split_h(1, 1, gap=2)
            self._leg_blocks(left, legs)
            self._pair(right, "", cash, color, GREY)
        else:
            self._pair(low, cash, "", GREY, GREY)

    # Logos: away on the left and home on the right, as on a scoreboard. Without
    # both of them, or on a 64x32 panel, the bet is drawn as text only.

    def _leg_logos(self, leg):
        if not self.show_logos or not leg["teams"]:
            return None
        found = [(key, self.logos.get(key)) for key in
                 (team_key(league, team) for league, team in leg["teams"])]
        return found if all(image for _, image in found) else None

    def _draw_logos(self, logos, left, right):
        for (key, image), region in zip(logos, (left, right)):
            self.draw_image(image, region, cache_key=f"bet-tracker:{key}")

    def _draw_logos_beside(self, logos, box):
        size = min(box.h, box.w * 23 // 100)
        self._draw_logos(logos, box.left_col(size), box.right_col(size))
        return box.left_col(box.w - size - 2).right_col(box.w - 2 * size - 4)

    @staticmethod
    def _fits(region, *texts):
        """Whether texts side by side fit in the smallest letters, 4 pixels each."""
        return 4 * sum(map(len, texts)) + 3 * (len(texts) - 1) <= region.w

    @staticmethod
    def _title(card, leg):
        if len(card["legs"]) == 1:
            return leg["label"]
        odds = f" {card['odds']:+.0f}" if card["odds"] else ""
        return f"{len(card['legs'])}-LEG{odds}"

    @staticmethod
    def _settled(card):
        return {"won": "WON", "lost": "LOST", "push": "PUSH"}.get(card["state"])

    def _note(self, card, leg):
        if card["state"] == "check":
            return card["note"]
        return "" if self._settled(card) else leg["note"]

    def _draw_between(self, card, leg, box, color):
        """Three short rows between two logos."""
        top, mid, low = box.split_v(4, 3, 3, gap=1)
        legs, note = card["legs"], self._note(card, leg)
        if len(legs) > 1:
            self._pair(top, self._title(card, leg), "", WHITE, WHITE)
            side = leg["points"] or leg["clock"]
            self._pair(mid, leg["label"], side if self._fits(mid, leg["label"], side) else "",
                       COLORS[leg["state"]], WHITE)
            if card["state"] == "check":
                self._pair(low, note, "", color, color)
                return
            cash = self._cash(card, True)
            left, right = low.split_h(3 * len(legs), 4 * len(cash), gap=2) if cash else (low, low)
            self._leg_blocks(left, legs)
            self._pair(right, "", cash, color, GREY)
            return
        self._pair(top, leg["label"], "", WHITE, WHITE)
        clock = leg["clock"].replace("End of", "End")
        if card["state"] == "check":
            clock = ""  # the note says why
        self._pair(mid, leg["points"], self._settled(card) or clock, WHITE, color)
        cash = self._cash(card, True).replace(" to win ", ">")
        if not self._fits(low, cash, note):
            cash = self._cash(card, False)
        if not self._fits(low, cash, note):
            cash = ""
        self._pair(low, cash, note, GREY, color)

    def _draw_logos_above(self, card, leg, logos, box, color):
        """Logos and score on top, and the bet below them over the whole width."""
        above, below = box.split_v(9, 11, gap=1)
        score = leg["points"] or "@"
        size = min(above.h, above.w * 36 // 100, (above.w - 4 * len(score) - 6) // 2)
        self._draw_logos(logos, above.left_col(size), above.right_col(size))
        middle = above.left_col(above.w - size - 2).right_col(above.w - 2 * size - 4)
        self._write((score, middle, WHITE, "center"))
        top, mid, low = below.split_v(1, 1, 1, gap=1)
        legs, note = card["legs"], self._note(card, leg)
        cash = self._cash(card, box.w >= 88)
        if len(legs) > 1:
            status = self._settled(card) or f"{self._hits(legs)}/{len(legs)}"
            title = self._title(card, leg)
            if not self._fits(top, title, status):
                title = title.split()[0]  # leave out the odds
            self._pair(top, title, status, WHITE, color)
            side = leg["clock"] if self._fits(mid, leg["label"], leg["clock"]) else ""
            self._pair(mid, leg["label"], side, COLORS[leg["state"]], WHITE)
            if card["state"] == "check":
                self._pair(low, note, "", color, color)
                return
            left, right = low.split_h(1, 1, gap=2)
            self._leg_blocks(left, legs)
            self._pair(right, "", cash, color, GREY)
            return
        status = self._settled(card) or leg["clock"]
        if note == status:
            note = ""
        above_status = self._fits(top, leg["label"], note)
        self._pair(top, leg["label"], note if above_status else "", WHITE, color)
        self._pair(mid, status, "", color, color)
        if above_status:
            self._pair(low, cash, "", GREY, GREY)
        else:
            self._pair(low, cash if self._fits(low, cash, note) else "", note, GREY, color)

    @staticmethod
    def _hits(legs):
        return sum(leg["state"] in ("won", "winning") for leg in legs)

    def _cash(self, card, roomy):
        if self.hide_amounts or not card["stake"]:
            return ""
        if card["profit"] is not None:
            return money(card["profit"], sign=True)
        stake = money(card["stake"])
        if card["to_win"] is None or not roomy:
            return stake
        # Shorter, because a parlay's row also holds its blocks.
        if len(card["legs"]) > 1:
            return f"{stake}>{money(round(card['to_win']))}"
        return f"{stake} to win {money(card['to_win'])}"

    def _leg_blocks(self, region, legs):
        """One small block per leg, colored by how it is doing."""
        gap = 1 if len(legs) > 6 else 2
        size = max(1, min(region.h - 1, (region.w + gap) // len(legs) - gap))
        y = region.y + (region.h - size) // 2
        for i, leg in enumerate(legs):
            x = region.x + i * (size + gap)
            if x + size > region.x + region.w:
                break
            self.display_manager.draw.rectangle((x, y, x + size - 1, y + size - 1),
                                                fill=COLORS[leg["state"]])

    def _pair(self, region, left, right, left_color, right_color):
        """Text at both ends of a row, sharing its width by their lengths."""
        for long, short in ((" TT ", " TT"), (" TT", " T")):
            # Shorter, because a line that is cut off reads as another line.
            if not self._fits(region, *filter(None, (left, right))):
                left = left.replace(long, short)
        if left and right:
            a, b = region.split_h(len(left), len(right), gap=3)
        else:
            a = b = region
        self._write((left, a, left_color, "left"), (right, b, right_color, "right"))

    def _write(self, *pieces):
        """Draw texts that belong together, in letters of one size and thickness.

        Each piece is (text, region, color, align). Empty ones are left out.
        """
        pieces = [piece for piece in pieces if piece[0]]
        bold, ladder = self.bold, BOLD_LADDER if self.bold else LADDER_GRID
        fits = [self._fit(piece, ladder, bold) for piece in pieces]
        if bold and not all(fit.fits and hasattr(fit.font, "load_char") for fit in fits):
            bold, ladder = False, LADDER_GRID
            fits = [self._fit(piece, ladder, bold) for piece in pieces]
        # Down to the smallest size that any of them needs. One that doesn't fit at
        # all is cut off in the smallest letters, without taking the others along.
        sizes = [step.family for step in ladder]
        ladder = ladder[max((sizes.index(fit.family) for fit in fits if fit.fits), default=0):]
        for piece in pieces:
            text, region, color, align = piece
            color = self._ink(color)
            if not bold:
                self.draw_fit(text, region, color=color, ladder=ladder, align=align)
                continue
            fit = self._fit(piece, ladder, bold)
            step = fit.width // len(text) + 1
            left, top = region.align_xy(step * len(text), fit.height, align, "center")
            self.display_manager.draw.point(
                [(left + i * step + x, top - fit.y_offset + y) for i, letter in enumerate(text)
                 for x, y in thick_pixels(fit.font, letter)], fill=color)

    def _fit(self, piece, ladder, bold):
        """A thick letter is one pixel wider."""
        text, region = piece[:2]
        width = region.w - len(text) if bold else region.w
        return self.layout.fit_text(text, (width, region.h), ladder=ladder, ellipsis=False)

    def _ink(self, color):
        if color == GREY:
            color = (255 * self.grey_brightness,) * 3
        return tuple(round(part * self.brightness) for part in color)

    def _draw_summary(self, card):
        box = self.layout.bounds.inset(1)
        won, lost, push = card["record"]
        record = f"{won}-{lost}" + (f"-{push}" if push else "")
        total = card["total"]
        color = GREEN if total > 0 else RED if total < 0 else GREY
        risk = "" if self.hide_amounts else money(card["at_risk"])
        if risk and box.w >= 96:
            risk += " at risk"
        if not card["plain"]:
            self._draw_period(card, box, record, color, risk)
            return
        top, low = box.split_v(3, 2, gap=1)
        if self.hide_amounts:
            self._pair(top, "BETS", record, WHITE, GREEN if won > lost else GREY)
        else:
            self._pair(top, record, money(total, sign=True), WHITE, color)
        self._pair(low, f"{card['open_bets']} open", risk, BLUE, GREY)

    def _draw_period(self, card, box, record, color, risk):
        """A summary that has to say which days it covers."""
        won, lost, _ = card["record"]
        roi = percent(card["roi"]) if self.show_roi and card["roi"] is not None else ""
        if roi and box.w >= 96:
            roi += " ROI"
        everything = card["period"] == "all"
        label = PERIOD_LABELS[card["period"]]
        cash = "" if self.hide_amounts else money(card["total"], sign=True)
        if box.w < 96:
            label = SHORT_LABELS.get(label, label)
            if roi and cash:
                cash = money(round(card["total"]), sign=True)
        rows = box.split_v(4, 4, 3, gap=1) if everything else box.split_v(1, 1, gap=1)
        self._pair(rows[0], label, record, WHITE,
                   (GREEN if won > lost else GREY) if self.hide_amounts else WHITE)
        self._pair(rows[1], cash, roi, color, GREY)
        if everything:
            self._pair(rows[2], f"{card['open_bets']} open", risk, BLUE, GREY)

    def _draw_breakdown(self, card):
        box = self.layout.bounds.inset(1)
        wide = box.w >= 96
        table = []
        for row in card["rows"]:
            won, lost, push = row["record"]
            total, label = row["profit"], row["label"]
            cells = [(label if wide else SHORT_LABELS.get(label, label), WHITE),
                     (f"{won}-{lost}" + (f"-{push}" if push and wide else ""), WHITE)]
            if not self.hide_amounts:
                cash = money(round(total), sign=True) if wide else short_money(total)
                cells.append(("" if row.get("no_money") else cash,
                              GREEN if total > 0 else RED if total < 0 else GREY))
            if self.show_roi and (wide or self.hide_amounts):  # no room for both on 64
                cells.append(("" if row["roi"] is None else percent(row["roi"]), GREY))
            table.append(cells)
        # Columns as wide as their longest text, so that the letters come out alike.
        widths = [max(1, *(len(text) for text, _ in column)) for column in zip(*table)]
        if not wide and not self.hide_amounts and sum(widths) * 4 + 4 > box.w:
            # Part of an amount would mislead: let the record's color tell instead.
            widths = widths[:2]
            table = [[label, (record, ink)] for label, (record, _), (_, ink) in table]
        # Rows keep their height when the last card has fewer of them.
        pieces = []
        for region, cells in zip(box.split_v(*[1] * card["size"], gap=1), table):
            for i, (area, (text, ink)) in enumerate(zip(
                    region.split_h(*widths, gap=3 if wide else 2), cells)):
                pieces.append((text, area, ink, "left" if i == 0 else "right"))
        self._write(*pieces)
