"""Adds one bet to Bet Tracker, as a start for your own client. Needs only Python.

    python add_bet.py http://192.168.1.50:5000

If your LEDMatrix page has a password, put an API token in LEDMATRIX_TOKEN first.
"""

import json
import os
import sys
import urllib.error
import urllib.request


def call(address, **params):
    headers = {"Content-Type": "application/json"}
    if os.environ.get("LEDMATRIX_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['LEDMATRIX_TOKEN']}"
    body = {"plugin_id": "bet-tracker", "action_id": "bets", "params": params}
    request = urllib.request.Request(f"{address.rstrip('/')}/api/v3/plugins/action",
                                     json.dumps(body).encode(), headers)
    try:
        with urllib.request.urlopen(request, timeout=60) as answer:
            return json.load(answer)
    except urllib.error.HTTPError as error:
        try:
            message = json.load(error).get("message")
        except ValueError:
            message = None
        sys.exit(f"Refused ({error.code}): {message or error.reason}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    bet = {"ref": "example-1", "league": "nfl", "game_date": "2027-01-10", "team": "KC",
           "bet_type": "spread", "line": -3.5, "odds": -110, "stake": 20}
    print(call(sys.argv[1], do="add", bets=[bet]))
