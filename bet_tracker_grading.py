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
                    "id": str(team.get("id") or ""), "logo": str(team.get("logo") or ""),
                }
            events.append({
                "id": str(event.get("id")), "start": str(event.get("date") or ""),
                "time_known": game.get("timeValid", True) is not False,
                "state": kind.get("state"), "completed": bool(kind.get("completed")),
                "status": str(kind.get("name") or ""),
                "detail": str(kind.get("shortDetail") or kind.get("description") or ""),
                "home": teams["home"], "away": teams["away"],
            })
        except (KeyError, IndexError, TypeError):
            continue  # one odd game must not lose the rest of the day
    return events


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


def find_game(events, league, team, game_number=1):
    """(event, "home"/"away", "") for the team, or (None, None, reason)."""
    wanted = _plain(team)
    if not wanted:
        return None, None, "Add a team"
    short = ALIASES.get(league, {}).get(team.strip().upper(), team.strip()).lower()

    def by_abbr(side):
        return side["abbr"].lower() == short

    def by_name(side):
        return wanted in [_plain(name) for name in side["names"]]

    def by_part(side):
        return any(f" {wanted} " in f" {_plain(name)} " for name in side["names"])

    # The surest kind of match wins; a looser one is tried only if it finds none.
    for test in (by_abbr, by_name, by_part):
        hits = [(e, where) for e in events for where in ("away", "home") if test(e[where])]
        if not hits:
            continue
        if len({e[where]["names"][0] if e[where]["names"] else e[where]["abbr"]
                for e, where in hits}) > 1:
            return None, None, "Which team?"
        hits.sort(key=lambda hit: hit[0]["start"])
        if game_number > len(hits):
            return None, None, "Game not found"
        return (*hits[game_number - 1], "")
    return None, None, "Game not found"


# -- judging one leg -------------------------------------------------------

def leg_label(leg, abbr=None):
    team = (abbr or leg["team"] or "?").strip()
    kind, line = leg["bet_type"], leg["line"]
    if kind == "spread":
        return f"{team} {'PK' if line == 0 else '?' if line is None else f'{line:+g}'}"
    if kind in ("over", "under"):
        return f"{team} {kind[0].upper()}{'?' if line is None else f'{line:g}'}"
    return f"{team} {'DRAW' if kind == 'draw' else 'ML'}"


def judge(leg, event, where):
    """(state, short note) for a leg whose game was found."""
    kind, line = leg["bet_type"], leg["line"]
    if kind in ("spread", "over", "under") and line is None:
        return "check", "Add the line"
    soccer = LEAGUES[leg["league"]][0] == "soccer"
    if kind == "draw" and not soccer:
        return "check", "Draw: soccer only"

    if event["status"] in ("STATUS_POSTPONED", "STATUS_CANCELED"):
        # Books differ on what happens next, so leave it to the person.
        return "check", event["detail"] or "Not played"
    if event["state"] == "pre":
        return "upcoming", ""
    over = event["state"] == "post"
    if over and not event["completed"]:
        # Abandoned or forfeited.
        return "check", event["detail"] or "Not played"
    if soccer and event["status"] in ("STATUS_FINAL_AET", "STATUS_FINAL_PEN"):
        # These bets settle on 90 minutes; the score here includes extra time.
        return "check", "Extra time"

    us, them = event[where]["score"], event["home" if where == "away" else "away"]["score"]
    if kind in ("over", "under"):
        gap = us + them - line
        if kind == "under":
            gap = -gap
        if over:
            return _settle(gap), ""
        if kind == "over":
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
