# Bet Tracker

A plugin for [LEDMatrix](https://github.com/ChuckBuilds/LEDMatrix).

![Every card, drawn with made-up bets](preview.png)

Type in each bet once. The panel then follows it with live scores and shows whether it
is winning, losing or settled, and what you are up or down overall.

It works with bets from any sportsbook, because it never contacts one: no login, no
password, nothing sent to DraftKings or anyone else. Scores come from ESPN's public
scoreboard, which needs no key. Your bets stay in LEDMatrix's own settings.

## Entering a bet

Open the plugin's tab, press **Add Item** under **Bets**, fill in the row and save.

| Column | What to enter |
|---|---|
| League | NFL, college football, NBA, men's college basketball, WNBA, MLB, NHL, or a soccer league |
| Game date | The day of the game, US Eastern time |
| Team | `KC`, `Chiefs` or `Kansas City`. For an over or under, either team |
| Bet | Moneyline, spread, over, under, or draw (soccer) |
| Line | `-3.5` for a spread, `47.5` for a total. Empty for a moneyline |
| Odds | American odds: `-110`, `150` |
| Stake $ | What you bet |
| Parlay | Empty for a single bet |
| Result | Leave on Automatic unless the score can't decide it |

**Parlays:** one row per leg, all with the same name under **Parlay** (such as `A`).
Put the stake and the *total* odds on the first row, and leave them empty on the others.

The slider button at the end of a row holds three more boxes: **Actual payout**
(for a cash-out, a boost, or a parlay with a pushed leg; include your stake),
**Bonus bet**, and **Doubleheader game**.

## Reading the panel

| Color | Meaning |
|---|---|
| Green | Winning now, or won |
| Red | Losing now, or lost |
| Amber | Level, an over that still needs points, or the row needs your attention |
| Blue | Not started |
| Grey | Push |

`+3.5` is how far you are ahead after the line. `Need 13` is what an over still needs.
A parlay shows one block per leg and steps through them. The last screen shows your
win-loss record, profit or loss, open bets and the amount at risk.

| Message | What to do |
|---|---|
| Game not found | Check the date, league and team |
| Which team? | More than one team matches. Use the short name, such as `NYG` |
| Add the line / Check the odds / Add the date | Fill in that box |
| Postponed, Extra time | Set **Result** once your sportsbook settles it |
| Add the payout | A leg pushed, which lowers the odds. Enter what you were paid |

## Settings

| Setting | Default | What it does |
|---|---|---|
| `enabled` | off | Show this plugin in the rotation |
| `bets` | empty | The table above, up to 200 rows |
| `hide_amounts` | off | Leave all dollar amounts off the panel |
| `show_summary` | on | Show the summary screen |
| `settled_days` | 1 | Days a finished bet keeps its own screen |
| `seconds_per_bet` | 6 | Time per bet. A parlay gets at least 3 seconds per leg |
| `max_duration` | 90 | Longest turn, in seconds |
| `live_priority` | off | Stay on the panel while one of your games is on |
| `live_update_interval` | 60 | Seconds between live score updates |
| `update_interval` | 1800 | Seconds between checks before a game |

## Limits

- No player props, futures, teasers with special rules, or first-half and period bets.
  You can still enter one with a stake and set **Result** yourself.
- Your sportsbook has the final say. A shortened baseball game, for example, may be
  graded differently there.
- College football covers FBS games.
- Profit and loss adds up the rows in the table, so deleting a row removes it.

## Install

On the LEDMatrix web page, open **Plugin Manager**, find **Install from GitHub** and paste
`https://github.com/gkjapo/ledmatrix-bet-tracker`.

For each update, raise `version` in `manifest.json` and add a matching entry at the top of
`versions`.

## Test

```bash
PYTHONPATH=/path/to/LEDMatrix python -m pytest test_bet_tracker.py
```
