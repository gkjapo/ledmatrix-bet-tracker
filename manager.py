"""Bet Tracker -- bets you type in, followed with live scores from ESPN.

update() fetches scores and publishes one finished list of cards.
display() only draws them, one after another, and returns False with no bets.
It never contacts a sportsbook.
"""

import time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from src.adaptive_layout import LADDER_GRID
from src.common.api_helper import APIHelper
from src.plugin_system.base_plugin import BasePlugin

from bet_tracker_grading import (
    LEAGUES, combine, find_game, judge, leg_label, profit, slim_events, win_amount,
)

SCOREBOARD_URL = "https://site.api.espn.com/apis/site/v2/sports/{}/{}/scoreboard"
CACHE_SECONDS = 400 * 86400  # finished games do not change
RETRY_SECONDS = 60           # after a failed fetch
SLOW_SECONDS = 6 * 3600      # a past day whose game is missing or was postponed
MAX_FETCHES = 12             # per update, so a long table fills in over a few
LEG_SECONDS = 3

GREEN, RED, AMBER = (0, 220, 70), (255, 50, 40), (255, 180, 0)
WHITE, GREY, BLUE = (255, 255, 255), (150, 150, 150), (70, 160, 255)
COLORS = {"won": GREEN, "winning": GREEN, "lost": RED, "losing": RED,
          "even": AMBER, "check": AMBER, "push": GREY, "upcoming": BLUE}
ORDER = {"winning": 0, "losing": 0, "even": 0, "check": 1, "upcoming": 2}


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


class BetTrackerPlugin(BasePlugin):

    def __init__(self, plugin_id, config, display_manager, cache_manager, plugin_manager):
        super().__init__(plugin_id, config, display_manager, cache_manager, plugin_manager)
        self.api = APIHelper(default_timeout=10, max_retries=2, logger=self.logger)
        self.days = {}    # (league, "YYYY-MM-DD") -> {"fetched": time, "events": [...]}
        self.failed = {}  # the same key -> when its last fetch failed
        self.data = None  # {"cards": [...], "live": bool}; replaced whole
        self._index = 0
        self._card_started = None
        self._load_config()

    # -- settings ----------------------------------------------------------

    def _load_config(self):
        """Read every setting here, so a save in the web UI applies them all."""
        get = self.config.get
        self.hide_amounts = bool(get("hide_amounts", False))
        self.show_summary = bool(get("show_summary", True))
        self.settled_days = int(get("settled_days", 1))
        self.seconds_per_bet = int(get("seconds_per_bet", 6))
        self.max_duration = int(get("max_duration", 90))
        self.live_update_interval = int(get("live_update_interval", 60))
        self.update_interval = int(get("update_interval", 1800))
        self.tickets = self._read_tickets(get("bets", []))

    def _read_tickets(self, rows):
        """The table as a list of bets, each a list of legs. Parlay rows are joined."""
        tickets, parlays = [], {}
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict) or not (str(row.get("team") or "").strip()):
                continue
            league = row.get("league") or "nfl"
            if league not in LEAGUES:
                continue
            day = str(row.get("game_date") or "").strip()
            try:
                date.fromisoformat(day)
            except ValueError:
                day = ""
            leg = {"league": league, "day": day, "team": str(row["team"]).strip(),
                   "bet_type": row.get("bet_type") or "moneyline",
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
        self._index, self._card_started = 0, None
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
        event, _, _ = find_game(stored["events"], leg["league"], leg["team"], leg["game_number"])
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
        due = self._due(time.time())
        if not due:
            return 3600
        return max(5, min(3600, min(due.values()) - time.time()))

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
        today = datetime.now(self._zone()).date()
        cards, at_risk, total, record, open_bets = [], 0, 0, [0, 0, 0], 0
        for legs in self.tickets:
            card = self._card(legs)
            made = card["profit"]
            if card["open"]:
                open_bets += 1
                at_risk += 0 if card["bonus"] else card["stake"]
            else:
                made = made or 0  # a bet entered without a stake
                total += made
                record[{"won": 0, "lost": 1, "push": 2}[card["state"]]] += 1
            days = [leg["day"] for leg in legs if leg["day"]]
            fresh = not days or (today - date.fromisoformat(max(days))).days <= self.settled_days
            if card["open"] or fresh:
                cards.append(card)
        cards.sort(key=lambda card: (ORDER.get(card["state"], 3), card["when"]))
        if self.show_summary and self.tickets:
            cards.append({"summary": True, "open_bets": open_bets, "at_risk": at_risk,
                          "total": round(total, 2), "record": record, "legs": []})
        live = any(leg["live"] for card in cards for leg in card["legs"])
        self.data = {"cards": cards, "live": live} if cards else None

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
                "when": min(view["when"] for view in views)}

    def _leg_view(self, leg):
        view = {"label": leg_label(leg), "state": leg["result"], "note": "", "live": False,
                "score": "", "clock": "", "when": leg["day"] or "9"}
        manual = leg["result"] != "auto"
        stored = self.days.get((leg["league"], leg["day"]))
        if not leg["day"]:
            if not manual:
                view.update(state="check", note="Add the date")
            return view
        if stored is None:
            if not manual:
                view.update(state="upcoming", clock=self._short_date(leg["day"]))
            return view
        event, where, reason = find_game(stored["events"], leg["league"], leg["team"],
                                         leg["game_number"])
        if event is None:
            if not manual:
                view.update(state="check", note=reason)
            return view
        away, home = event["away"], event["home"]
        view["label"] = leg_label(leg, event[where]["abbr"])
        view["when"] = event["start"] or leg["day"]
        if event["state"] == "pre":
            view["score"] = f"{away['abbr']} @ {home['abbr']}"
            view["clock"] = self._kickoff(event, leg["day"])
        else:
            view["score"] = f"{away['abbr']} {away['score']} {home['abbr']} {home['score']}"
            # "4:12 - 3rd" reads faster as "3rd 4:12"
            view["clock"] = " ".join(reversed(event["detail"].split(" - ", 1)))
        if not manual:
            view["state"], view["note"] = judge(leg, event, where)
            view["live"] = event["state"] == "in" and view["state"] != "check"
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
        return bool(data and data["live"])

    def _seconds(self, card):
        return max(self.seconds_per_bet, LEG_SECONDS * len(card["legs"]))

    def get_display_duration(self):
        data = self.data
        total = sum(self._seconds(card) for card in data["cards"]) if data else 0
        return max(1, min(self.max_duration, total))

    def display(self, force_clear=False):
        data = self.data
        if data is None:
            return False  # the rotation moves on instead of showing a blank panel
        cards, now = data["cards"], time.monotonic()
        if force_clear:
            self.display_manager.clear()
            if self._card_started is not None:
                # Everything fits in a turn: start over. If not, carry on.
                fits = sum(self._seconds(card) for card in cards) <= self.max_duration
                self._index = 0 if fits else self._index + 1
            self._card_started = now
        elif self._card_started is None:
            self._card_started = now
        elif now - self._card_started >= self._seconds(cards[self._index % len(cards)]):
            self._index += 1
            self._card_started = now
        self._index %= len(cards)
        self._draw_card(cards[self._index], now - self._card_started)
        self.display_manager.update_display()
        return True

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

        color = COLORS[card["state"]]
        bar = max(2, height // 16)
        draw.rectangle((0, 0, bar - 1, height - 1), fill=color)
        box = self.layout.bounds.inset(1)
        box = box.right_col(box.w - bar - 1)
        legs = card["legs"]
        leg = legs[int(elapsed // LEG_SECONDS) % len(legs)]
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

        if tall:
            top, mid, low, last = box.split_v(4, 3, 3, 3, gap=1)
            self._pair(top, title, "", WHITE, WHITE)
            self._pair(mid, middle, "", middle_color, WHITE)
            if parlay and not note:
                self._leg_blocks(low, legs)
            else:
                self._pair(low, status if note != status else "", note, color, color)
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
        if left and right:
            a, b = region.split_h(len(left), len(right), gap=3)
            self.draw_fit(left, a, color=left_color, ladder=LADDER_GRID, align="left")
            self.draw_fit(right, b, color=right_color, ladder=LADDER_GRID, align="right")
        elif left:
            self.draw_fit(left, region, color=left_color, ladder=LADDER_GRID, align="left")
        elif right:
            self.draw_fit(right, region, color=right_color, ladder=LADDER_GRID, align="right")

    def _draw_summary(self, card):
        box = self.layout.bounds.inset(1)
        won, lost, push = card["record"]
        record = f"{won}-{lost}" + (f"-{push}" if push else "")
        total = card["total"]
        color = GREEN if total > 0 else RED if total < 0 else GREY
        risk = "" if self.hide_amounts else money(card["at_risk"])
        if risk and box.w >= 96:
            risk += " at risk"
        top, low = box.split_v(3, 2, gap=1)
        if self.hide_amounts:
            self._pair(top, "BETS", record, WHITE, GREEN if won > lost else GREY)
        else:
            self._pair(top, record, money(total, sign=True), WHITE, color)
        self._pair(low, f"{card['open_bets']} open", risk, BLUE, GREY)
