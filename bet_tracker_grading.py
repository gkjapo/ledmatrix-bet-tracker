"""Bet Tracker rules: find a bet's game, and work out how the bet is doing.

No network and no drawing here, so all of it can be tested on its own.

A leg's state is one of:
  upcoming, winning, losing, even   the game is not over
  won, lost, push                   settled
  check                             the person has to look at the row
"""

import re
import unicodedata

# key: (sport, league, extra query)  -- the parts of ESPN's scoreboard address
LEAGUES = {
    "nfl": ("football", "nfl", {}),
    "ncaaf": ("football", "college-football", {"groups": "80"}),
    "nba": ("basketball", "nba", {}),
    "ncaam": ("basketball", "mens-college-basketball", {"groups": "50"}),
    "wnba": ("basketball", "wnba", {}),
    "mlb": ("baseball", "mlb", {}),
    "nhl": ("hockey", "nhl", {}),
    "epl": ("soccer", "eng.1", {}),
    "laliga": ("soccer", "esp.1", {}),
    "seriea": ("soccer", "ita.1", {}),
    "bundesliga": ("soccer", "ger.1", {}),
    "ligue1": ("soccer", "fra.1", {}),
    "mls": ("soccer", "usa.1", {}),
    "ucl": ("soccer", "uefa.champions", {}),
}

# Short names people type or see at a sportsbook -> the one ESPN uses.
ALIASES = {
    "nfl": {"WAS": "WSH", "JAC": "JAX", "ARZ": "ARI"},
    "nba": {"GSW": "GS", "NYK": "NY", "SAS": "SA", "NOP": "NO", "UTA": "UTAH",
            "WAS": "WSH", "PHO": "PHX", "BRK": "BKN", "CHO": "CHA"},
    "mlb": {"CWS": "CHW", "WAS": "WSH", "AZ": "ARI", "TBR": "TB", "KCR": "KC",
            "SDP": "SD", "SFG": "SF", "OAK": "ATH"},
    "nhl": {"TBL": "TB", "NJD": "NJ", "SJS": "SJ", "LAK": "LA", "WAS": "WSH",
            "UTA": "UTAH", "MON": "MTL"},
}

# The parts of a game a bet can cover: (first period, last period), as ESPN counts them.
# None as the last one means to the end, overtime included, as sportsbooks do for
# second halves. Quarters and hockey periods never include overtime.
_HALVES = {"1h": (1, 2), "2h": (3, None)}
_QUARTERS = {"1q": (1, 1), "2q": (2, 2), "3q": (3, 3), "4q": (4, 4)}
PARTS = {
    "football": {**_HALVES, **_QUARTERS},
    "basketball": {**_HALVES, **_QUARTERS},
    "ncaam": {"1h": (1, 1), "2h": (2, None)},  # plays halves, not quarters
    "hockey": {"p1": (1, 1), "p2": (2, 2), "p3": (3, 3)},
    "baseball": {"i1": (1, 1), "f3": (1, 3), "f5": (1, 5), "f7": (1, 7)},
    "soccer": {"1h": (1, 1), "2h": (2, 2)},
}
PART_LABELS = {"i1": "1INN"}  # the others are their own name in capitals
GAME_TOTALS = ("over", "under")  # on both teams' points
TOTALS = GAME_TOTALS + ("team_over", "team_under")
NO_SCORE = "No period score"

OPEN_STATES = ("upcoming", "winning", "losing", "even", "check")


# -- reading ESPN ----------------------------------------------------------

def slim_events(payload):
    """The few fields we use, from an ESPN scoreboard answer. None if it isn't one."""
    if not isinstance(payload, dict) or not isinstance(payload.get("events"), list):
        return None
    events = []
    for event in payload["events"]:
        try:
            game = event["competitions"][0]
            status = game.get("status") or event["status"]
            kind = status["type"]
            teams = {}
            for side in game["competitors"]:
                team = side["team"]
                teams[side["homeAway"]] = {
                    "abbr": str(team.get("abbreviation") or team.get("shortDisplayName") or "?"),
                    "names": [str(team[k]) for k in
                              ("displayName", "shortDisplayName", "location", "name", "nickname")
                              if team.get(k)],
                    "score": _score(side.get("score")),
                    "periods": _periods(side, game, _score(status.get("period"))),
                    "id": str(team.get("id") or ""), "logo": str(team.get("logo") or ""),
                }
            events.append({
                "id": str(event.get("id")), "start": str(event.get("date") or ""),
                "time_known": game.get("timeValid", True) is not False,
                "state": kind.get("state"), "completed": bool(kind.get("completed")),
                "status": str(kind.get("name") or ""), "period": _score(status.get("period")),
                "detail": str(kind.get("shortDetail") or kind.get("description") or ""),
                "home": teams["home"], "away": teams["away"],
            })
        except (KeyError, IndexError, TypeError):
            continue  # one odd game must not lose the rest of the day
    return events


def _periods(side, game, now):
    """Points in each period, in order, or [] if ESPN doesn't say or they don't add up."""
    if side.get("linescores"):
        lines = side["linescores"]
        points = [_score(line.get("value")) for line in lines]
        if [line.get("period", i) for i, line in enumerate(lines, 1)] != [
                *range(1, len(lines) + 1)]:
            return []
    elif isinstance(game.get("details"), list):
        # Soccer has no scores by half, but every goal with its time. ESPN gives added
        # time as the minute it follows: 45'+3' is 2700 seconds.
        points = [0, 0, 0]
        for play in game["details"]:
            if (play.get("scoringPlay") and not play.get("shootout")
                    and str(play["team"]["id"]) == str(side["team"].get("id"))):
                seconds = play["clock"]["value"]
                points[0 if seconds <= 2700 else 1 if seconds <= 5400 else 2] += 1
    elif _score(side.get("score")) == 0:
        return [0] * now  # nothing scored yet, so nothing in any period
    else:
        return []
    return points if sum(points) == _score(side.get("score")) else []


def _score(value):
    if isinstance(value, dict):
        value = value.get("value")
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


# -- finding the game ------------------------------------------------------

def _plain(text):
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9& ]+", " ", text.lower()).split())


def _closeness(side, league, team):
    """How surely this is the team that was typed: 0 is best. None if it isn't."""
    wanted = _plain(team)
    typed = team.strip()
    # As typed too: ESPN changes some, such as Utah's from UTAH to UTA in the NHL.
    short = {typed.lower(), ALIASES.get(league, {}).get(typed.upper(), typed).lower()}
    names = [_plain(name) for name in side["names"]]
    if side["abbr"].lower() in short:
        return 0
    if wanted in names:
        return 1
    return 2 if wanted and any(f" {wanted} " in f" {name} " for name in names) else None


def _full_name(side):
    return side["names"][0] if side["names"] else side["abbr"]


def find_game(events, league, team, game_number=1, opponent=""):
    """(event, "home"/"away", "") for the team, or (None, None, reason).

    With an opponent, only a game between the two counts."""
    if not _plain(team):
        return None, None, "Add a team"
    hits = []
    for event in events:
        for where, other in (("away", "home"), ("home", "away")):
            close = [_closeness(event[where], league, team)]
            if opponent:
                close.append(_closeness(event[other], league, opponent))
            if None not in close:
                hits.append((sum(close), event, where))
    if not hits:
        alone = opponent and any(_closeness(event[where], league, name) is not None
                                 for event in events for where in ("away", "home")
                                 for name in (team, opponent))
        return None, None, "Check the teams" if alone else "Game not found"
    # The surest kind of match wins; a looser one counts only if there is no better.
    best = min(close for close, _, _ in hits)
    hits = [(event, where) for close, event, where in hits if close == best]
    if opponent:  # "Los Angeles" twice fits one game both ways round
        hits = list({id(event): (event, where) for event, where in reversed(hits)}.values())
        found = {frozenset((_full_name(event["away"]), _full_name(event["home"])))
                 for event, _ in hits}
    else:
        found = {_full_name(event[where]) for event, where in hits}
    if len(found) > 1:
        return None, None, "Which team?"
    hits.sort(key=lambda hit: hit[0]["start"])
    if game_number > len(hits):
        return None, None, "Game not found"
    return (*hits[game_number - 1], "")


# -- judging one leg -------------------------------------------------------

def parts_of(league):
    return PARTS.get(league) or PARTS[LEAGUES[league][0]]


def part_points(leg, event):
    """(away, home) points in the part of the game this leg covers. None if unknown."""
    part = leg.get("period", "game")
    if part == "game":
        return event["away"]["score"], event["home"]["score"]
    span = parts_of(leg["league"]).get(part)
    if span is None:
        return None
    first, last = span
    sides = [event[where].get("periods") or [] for where in ("away", "home")]
    # A game cut short, or a period ESPN left out, must not count as no points.
    needed = min(event.get("period", 0), last or first)
    if event["completed"]:
        needed = last or first
    if min(map(len, sides)) < needed:
        return None
    return tuple(sum(points[first - 1:last]) for points in sides)


def _progress(leg, event):
    """Whether the part this leg covers is "pre", "in" or "post"."""
    part = leg.get("period", "game")
    if part == "game" or event["state"] != "in":
        return event["state"]
    first, last = parts_of(leg["league"])[part]
    now = event.get("period", 0)
    if now < first:
        return "pre"
    if last and (now > last or now == last and event["status"] in (
            "STATUS_HALFTIME", "STATUS_END_PERIOD")):
        return "post"
    return "in"


def leg_label(leg, abbr=None):
    team = (abbr or leg["team"] or "?").strip()
    part = leg.get("period", "game")
    if part != "game":
        team += f" {PART_LABELS.get(part, part.upper())}"
    kind, line = leg["bet_type"], leg["line"]
    if kind == "spread":
        return f"{team} {'PK' if line == 0 else '?' if line is None else f'{line:+g}'}"
    if kind in TOTALS:
        side = "TT " if kind.startswith("team_") else ""
        letter = kind.removeprefix("team_")[0].upper()
        return f"{team} {side}{letter}{'?' if line is None else f'{line:g}'}"
    return f"{team} {'DRAW' if kind == 'draw' else 'ML'}"


def judge(leg, event, where):
    """(state, short note) for a leg whose game was found."""
    kind, line = leg["bet_type"], leg["line"]
    if (kind == "spread" or kind in TOTALS) and line is None:
        return "check", "Add the line"
    soccer = LEAGUES[leg["league"]][0] == "soccer"
    if kind == "draw" and not soccer:
        return "check", "Draw: soccer only"
    part = leg.get("period", "game")
    if part != "game" and part not in parts_of(leg["league"]):
        return "check", "Wrong period"

    if event["status"] in ("STATUS_POSTPONED", "STATUS_CANCELED"):
        # Books differ on what happens next, so leave it to the person.
        return "check", event["detail"] or "Not played"
    if event["state"] == "post" and not event["completed"]:
        # Abandoned or forfeited.
        return "check", event["detail"] or "Not played"
    progress = _progress(leg, event)
    if progress == "pre":
        return "upcoming", ""
    over = progress == "post"
    if soccer and part == "game" and event["status"] in ("STATUS_FINAL_AET", "STATUS_FINAL_PEN"):
        # These bets settle on 90 minutes; the score here includes extra time.
        return "check", "Extra time"

    points = part_points(leg, event)
    if points is None:
        return "check", NO_SCORE
    us, them = points if where == "away" else points[::-1]
    if kind in TOTALS:
        gap = us + (0 if kind.startswith("team_") else them) - line
        if kind.endswith("under"):
            gap = -gap
        if over:
            return _settle(gap), ""
        if kind.endswith("over"):
            return ("winning", "Over") if gap > 0 else ("even", f"Need {_need(-gap)}")
        return ("losing", "Over") if gap < 0 else ("winning", f"{gap:g} left")
    if kind == "draw":
        level = us == them
        return (("won" if level else "lost") if over else ("winning" if level else "losing")), ""

    margin = us - them + (line if kind == "spread" else 0)
    if over:
        if margin == 0 and kind == "moneyline" and soccer:
            return "lost", ""  # three-way market: the draw was its own bet
        return _settle(margin), ""
    note = f"{margin:+g}" if margin else "Even"
    if margin == 0:
        return ("losing" if kind == "moneyline" and soccer else "even"), note
    return ("winning" if margin > 0 else "losing"), note


def _need(gap):
    """Whole points still needed to go over: 0 short of 44 needs 1, 3.5 needs 4."""
    return int(gap) + 1


def _settle(value):
    return "won" if value > 0 else "lost" if value < 0 else "push"


# -- judging the whole bet -------------------------------------------------

def number(value):
    """A number from the settings, or None when the box was left empty."""
    if value is None or isinstance(value, bool) or value == "":
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if abs(value) < 1e9 else None  # also drops NaN and infinity


def win_amount(stake, odds):
    """Profit on a win at American odds, or None if those are not odds."""
    if odds is None or -100 < odds < 100:
        return None
    return round(stake * (odds / 100 if odds > 0 else 100 / -odds), 2)


def combine(states):
    """One state for a bet from its legs' states."""
    if len(states) == 1:
        return states[0]
    if "lost" in states:
        return "lost"
    if "check" in states:
        return "check"
    if all(state in ("won", "push") for state in states):
        # A pushed leg drops out and lowers the odds, which only the book knows.
        return "won" if "push" not in states else "push" if "won" not in states else "check"
    if "losing" in states:
        return "losing"
    if "even" in states:
        return "even"
    if "winning" in states or "won" in states:
        return "winning"
    return "upcoming"


def profit(state, stake, odds, bonus, payout):
    """What a settled bet made or cost; None while it is open."""
    cost = 0 if bonus else stake
    if payout is not None:
        return round(payout - cost, 2)
    if state == "won":
        return win_amount(stake, odds)
    return {"lost": -cost, "push": 0}.get(state)
