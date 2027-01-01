# Bet Tracker API

Lets your own programs add bets, list them, remove them and read your results. It changes the same **Bets**
table as the settings page, so everything you add shows up there too.

It uses the LEDMatrix web server you already have: no extra port and nothing to turn on.

## Making a call

Every call is a `POST` to the same address, with JSON:

```bash
curl http://your-pi-ip:5000/api/v3/plugins/action \
  -H "Content-Type: application/json" \
  -d '{"plugin_id": "bet-tracker", "action_id": "bets", "params": {
        "do": "add",
        "bets": [{"ref": "my-app-1001", "league": "nfl", "game_date": "2027-01-10",
                  "team": "KC", "bet_type": "spread", "line": -3.5,
                  "odds": -110, "stake": 20}]}}'
```

`plugin_id` and `action_id` are always the same. `params` says what to do.
[examples/add_bet.py](examples/add_bet.py) is a small client in Python.

A call takes a moment, because LEDMatrix starts a program for each one. Send many bets in
one call instead of one call per bet. The panel shows them after a few seconds.

## Who can use it

LEDMatrix has no password until you set one, and until then anyone on your home network can
use this API, as they can the settings page. To change that, set a password under
**General > Security** on the LEDMatrix page and make an API token there. Then send it
along with every call:

```
Authorization: Bearer lmx_...
```

Don't open your LEDMatrix to the internet for this. A web page on another site can't call
it either: LEDMatrix refuses that, so call it from a program or a server.

## Add bets

`{"do": "add", "bets": [...]}`

| Field | | What to send |
|---|---|---|
| `league` | needed | `nfl`, `ncaaf`, `nba`, `ncaam`, `wnba`, `mlb`, `nhl`, `epl`, `laliga`, `seriea`, `bundesliga`, `ligue1`, `mls`, `ucl` |
| `game_date` | needed | The day of the game, US Eastern time: `2027-01-10` |
| `team` | needed | `KC`, `Chiefs` or `Kansas City` |
| `bet_type` | needed | `moneyline`, `spread`, `over`, `under`, `team_over`, `team_under`, `draw` (soccer) |
| `line` | for all but moneyline and draw | `-3.5` for a spread, `47.5` for a total |
| `opponent` | | The other team, for an `over` or `under` |
| `odds` | | American odds, a whole number: `-110`, `150` |
| `stake` | | What you bet |
| `period` | | `game` (default); `1h`, `2h`; `1q` to `4q`; `p1` to `p3` (hockey); `i1`, `f3`, `f5`, `f7` (baseball) |
| `parlay` | | A name of up to 20 characters. Legs with the same name are one parlay |
| `bonus_bet` | | `true` for a bonus bet |
| `game_number` | | `2` for the second game of a doubleheader |
| `result` | | `auto` (default), `won`, `lost`, `push` |
| `payout` | | The total paid back, stake included. It settles the bet |
| `ref` | | Your own id for this bet, up to 64 characters |

The answer:

```json
{"status": "success", "added": ["my-app-1001"], "existing": []}
```

- **Send a `ref`.** A bet whose `ref` is already in the table is not added again but listed
  under `existing`, so you can safely repeat a call that got no answer. It is not changed
  either. Once a bet is deleted from the table, its `ref` can be added again. Without a
  `ref` the bet gets one, which you find under `added`, and repeating the call adds it twice.
- **Parlays:** send all legs in one call, under a name that isn't in the table yet. Put the
  stake and the total odds on one leg only.
- **All or nothing:** if one bet is wrong, none is added.
- The table holds 200 bets.
- A team name isn't checked here. If the panel shows **Game not found**, correct it on the
  settings page.

## List bets

`{"do": "list"}` gives `{"status": "success", "bets": [...]}`, every row of the table with the
fields above. Bets typed in by hand have no `ref`. `result` is what was entered, so a bet
that Bet Tracker settled from the score still says `auto`. See [Results](#results) for those.

## Remove bets

`{"do": "remove", "refs": ["my-app-1001"]}` gives
`{"status": "success", "removed": ["my-app-1001"], "not_found": []}`.

This is the same as deleting the row on the settings page. A settled bet stays in your totals.
To change a bet that hasn't settled, remove it and add it again.

After removing a settled bet, wait a minute before adding another bet on the same game.
Otherwise Bet Tracker may take the new one for a correction of the old one.

## Results

`{"do": "results"}` gives every settled bet, also those whose row was deleted, and the totals
as the panel shows them. It changes nothing. It needs Bet Tracker 1.12.0.

```json
{"status": "success", "today": "2027-01-11",
 "totals": {"today": {"record": [1, 0, 0], "profit": 18.18, "roi": 90.9}, "week": {}, "month": {}, "year": {}, "all": {}},
 "open": {"bets": 2, "at_risk": 40},
 "starting": {"record": [10, 8, 1], "profit": 55, "leagues": {"nfl": {"record": [10, 8, 1], "profit": 55}}},
 "settled": [{"state": "won", "profit": 18.18, "risked": 20, "day": "2027-01-11", "league": "nfl",
              "kind": "spread", "settled_at": 1799715600, "legs": [{"league": "nfl", "team": "KC"}]}]}
```

(Shortened: each period has the same fields as `today`, and each leg the fields of a table row.)

| Field | What it is |
|---|---|
| `today` | The date in LEDMatrix's time zone. Weeks start on Monday |
| `record` | Won, lost, pushed |
| `roi` | Profit as a percentage of the amount risked. `null` if nothing was |
| `open` | Bets that haven't settled, as of the plugin's last look at the scores |
| `starting` | What was entered as the starting record. It is included in `totals.all` only, never in `roi` |
| `state` | `won`, `lost` or `push` |
| `risked` | The stake, or 0 for a bonus bet |
| `day` | The date of the game, or of a parlay's last one. It can be empty |
| `league` | As above, or `mixed` for a parlay across leagues |
| `kind` | The `bet_type`, or `parlay` |
| `settled_at` | About when it settled, in seconds since 1970 |

## When something is wrong

You get status `400` and a message that says what to fix:

```json
{"status": "error", "message": "bets[0].line: is needed for a spread"}
```

`401` means that a token is needed or is wrong, and `404` that Bet Tracker isn't installed or
is older than 1.11.0.

On LEDMatrix 3.8.0, `true`, `false` and `null` in a call don't work because of a bug there.
Leave empty fields out, or update LEDMatrix.
