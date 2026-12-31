"""Rebuilds fixtures/mock.json, the invented games the preview is drawn from."""
import json
from pathlib import Path


def game(day, away, home, scores=(0, 0), state="pre", detail="", status="", hour=18):
    side = lambda abbr, name, score: {"abbr": abbr, "names": [name, name.split()[-1]], "score": score}
    return {"id": f"{away[0]}{home[0]}", "start": f"{day}T{hour:02d}:00Z", "time_known": True,
            "state": state, "completed": state == "post", "status": status, "detail": detail,
            "away": side(*away, scores[0]), "home": side(*home, scores[1])}


BUF, KC = ("BUF", "Buffalo Bills"), ("KC", "Kansas City Chiefs")
PHI, DAL = ("PHI", "Philadelphia Eagles"), ("DAL", "Dallas Cowboys")
LAL, GS = ("LAL", "Los Angeles Lakers"), ("GS", "Golden State Warriors")
NYR, BOS = ("NYR", "New York Rangers"), ("BOS", "Boston Bruins")
D, P = "2026-01-11", "2026-01-10"
days = {
    ("nfl", D): [game(D, BUF, KC, (14, 21), "in", "4:12 - 3rd"),
                 game(D, PHI, DAL, hour=23)],
    ("nba", D): [game(D, LAL, GS, (88, 97), "in", "8:40 - 4th")],
    ("nhl", P): [game(P, NYR, BOS, (4, 2), "post", "Final")],
}
data = {f"bet-tracker_{league}_{day}": {"fetched": 1768161600, "events": events}
        for (league, day), events in days.items()}
Path(__file__).with_name("fixtures").joinpath("mock.json").write_text(json.dumps(data, indent=1) + "\n")
