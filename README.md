# Bet Tracker

A plugin for [LEDMatrix](https://github.com/ChuckBuilds/LEDMatrix).

![Bets with team logos on a 128x32 and a 128x64 panel, drawn with made-up bets](preview.png)

Type in each bet once. The panel then follows it with live scores and shows whether it
is winning, losing or settled, and what you are up or down overall.

It works with bets from any sportsbook, because it never contacts one: no login, no
password, nothing sent to DraftKings or anyone else. Scores come from ESPN's public
scoreboard, which needs no key. Your bets stay on your LEDMatrix.

## Entering a bet

Open the plugin's tab, press **Add Item** above the **Bets** table, fill in the row and save.
New rows go to the top.

| Column | What to enter |
|---|---|
| League | NFL, college football, NBA, men's college basketball, WNBA, MLB, NHL, or a soccer league |
| Game date | The day of the game, US Eastern time |
| Bet | Moneyline, spread, over, under, team total over or under, or draw (soccer) |
| Team | `KC`, `Chiefs` or `Kansas City` |
| Other team | Appears for an over or under: enter both teams, in any order |
| Period | Full game, or the half, quarter, hockey period or first innings the bet is on |
| Line | `-3.5` for a spread, `47.5` for a total, `24.5` for a team total. Empty for a moneyline |
| Odds | American odds: `-110`, `150` |
| Stake $ | What you bet |
| Parlay | Empty for a single bet |
| Result | Leave on Automatic unless the score can't decide it |

**Halves, quarters and other periods:** choose the part of the game under **Period**. Any kind
of bet can be on a period, and the list shows only what the league plays:

| Sport | Periods |
|---|---|
| Football, NBA, WNBA | Halves and quarters |
| Men's college basketball, soccer | Halves |
| Hockey | 1st, 2nd and 3rd period |
| Baseball | 1st inning, and first 3, 5 or 7 innings |

The bet settles when its period ends, without waiting for the end of the game; baseball
settles when the next inning starts. Overtime counts in the 2nd half in football and
basketball, but not in the 4th quarter or in a hockey period. A tied period is a push on a
moneyline, except in soccer. If your sportsbook does it differently, set **Result** yourself.

**Team totals:** choose **Team total over** or **Team total under**, and enter the team whose
points count.

**Game totals:** an over or under counts both teams' points, so enter both. Rows with only one
team, such as those from before version 1.7, still work.

**Parlays:** one row per leg, all with the same name under **Parlay** (such as `A`).
Put the stake and the *total* odds on one of the rows, and leave them empty on the others.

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

`KC 1H O24.5` is over 24.5 points in the first half of the Chiefs' game. `TT` is a team total,
so `KC TT O24.5` counts only the Chiefs' points. A bet on a period shows the score of that
period once it has started.

Both teams' logos are shown with each bet: away on the left and home on the right, or above
the bet on panels at least 48 tall. The score between them is in the same order. To make
room, `$20>$18.18` stands for $20 to win $18.18. A bet is shown as text only when its game
isn't found, when a logo is missing, or on a 64x32 panel. Turn off `show_logos` to always
have text only.

| Message | What to do |
|---|---|
| Game not found | Check the date, league and team |
| Check the teams | The two teams don't play each other that day. Check both names and the date |
| Which team? | More than one team matches. Use the short name, such as `NYG` |
| Add the line / Check the odds / Add the date | Fill in that box |
| Wrong period | The league doesn't play that period. Choose another |
| No period score | ESPN has no usable score for the period. If it stays, set **Result** |
| Postponed, Extra time | Set **Result** once your sportsbook settles it |
| Add the payout | A leg pushed, which lowers the odds. Enter what you were paid |

## Saved history

A bet is saved once it settles, and still counts after you delete its row. So you can
clear old rows whenever you like and keep your totals. A parlay is saved as one bet.

- **Settled bets are locked** in the table, so that they are not changed by accident. You can
  still delete them. This is checked when the page opens: reload it to lock bets that have
  settled since.
- **Correcting a bet:** press the lock button on its row, change it and save. The saved
  result follows. To correct a bet you already deleted, type the row again exactly as it was,
  save, and then change it.
  If you change the period of a settled bet along with its bet, line, odds or stake, it is
  taken as a new bet and the old result stays.
- **Removing a bet from the totals:** unlock it, set **Result** to Automatic, clear **Game date** and
  **Actual payout**, and save. Then delete the row.
- **Deleting too early:** a bet deleted before the plugin has seen it settle is not saved.
  Neither is one that settles and is deleted while the plugin is turned off.
- **Clearing a parlay:** deleting some rows of a settled parlay leaves its result as it was.
  To correct a parlay, change its rows instead.

Rows have no number of their own, so after each save the plugin works out which rows were
edited and which are new. A row is the same bet if its game is the same, or if only one of
league, date, team and doubleheader game changed and the bet, line, odds and stake did not.
Otherwise the old bet is kept and the row counts as a new one. This can go wrong in two ways:

- **You changed the game and the bet in one save**, or **moved a settled bet to today or
  later.** Both the old and the new bet count. To fix it, type the old row again exactly as
  it was, then remove it as above. To avoid it, change one thing per save.
- **You deleted a settled bet and added another on the same game in one save.** The new row
  may be taken for a correction of the old one. Delete first, save, and then add.

A result that was replaced by an edit stays in the file under `replaced`, not counted.

**The file** is `assets/plugins/bet-tracker/uploads/history.json` in the LEDMatrix folder.
LEDMatrix includes it in its backups, and updating or uninstalling the plugin leaves it
alone. Anyone who can open your LEDMatrix web page can also read it, as they can the bets
in your settings, unless you set a password under **General > Security**.

**To start over**, delete that file. Settled bets that are still in the table are saved
again, so clear those rows first if you don't want them.

If the file is ever damaged, it is kept next to the new one with `unreadable` in its name.

## Totals

- **Periods:** a bet belongs to the date of its game, or of a parlay's last leg, not to the
  day it was graded. A bet without a date counts in all time only. "Today" follows the
  LEDMatrix time zone, and weeks start on Monday.
- **Starting totals** count in all time only. See below.
- **Return on investment** is profit divided by the amount risked on settled bets. A push
  counts as risked. A bonus bet's stake does not, but what it wins is profit. Starting
  profit is left out, because the amount risked for it isn't known.
- **Hidden amounts:** `hide_amounts` hides every dollar figure. Return on investment is a
  percentage and still shows if you turn it on.
- **Breakdowns** cover all time. A parlay across leagues is listed as `MIXED`. On panels 64
  wide, names are shortened, pushes are left out, and return on investment appears only
  when amounts are hidden. If a long record leaves no room for the amounts, the record is
  green when you are up and red when you are down.

## Starting from an earlier record

You can enter what you had won and lost before you used the plugin. All of it is optional,
and you can fill in the record without the money.

- **Overall:** `starting_wins`, `starting_losses`, `starting_pushes` and `starting_profit`.
- **By league:** one row per league under **Starting Records by League**. These also show in
  the results by league, if you turn those on.

The overall numbers should include the leagues; they are not added together. If you leave
the overall record at 0, the league records are added up for you, and the same goes for
profit. So fill in both only when your overall record has bets that are in no league row.

Don't include bets that are in the table or were already saved by the plugin, or they count
twice. If you leave a league's profit empty, its profit covers only bets the plugin followed.
Results by bet type leave out starting totals.

## Settings

| Setting | Default | What it does |
|---|---|---|
| `enabled` | off | Show this plugin in the rotation |
| `bets` | empty | The table above, up to 200 rows |
| `hide_amounts` | off | Leave all dollar amounts off the panel |
| `show_logos` | on | Show both teams' logos with each bet |
| `show_summary` | on | Show the summary screens |
| `summary_periods` | all time | A summary for today, this week, this month, this year or all time |
| `show_roi` | off | Add return on investment to the summaries and breakdowns |
| `show_league_breakdown` | off | Record and profit for each league |
| `show_bet_type_breakdown` | off | Record and profit for each bet type |
| `starting_wins`, `starting_losses`, `starting_pushes` | 0 | Your record from before you used the plugin |
| `starting_profit` | 0 | Your profit from before; negative for a loss |
| `starting_leagues` | empty | Your record and profit from before, for each league |
| `text_brightness` | 100 | Brightness of all words and numbers, in percent |
| `amount_brightness` | 60 | Brightness of grey text, such as stakes and ROI, in percent. 100 is white |
| `text_thickness` | normal | `bold` for thicker letters. They may be smaller, and rows without room stay normal |
| `settled_days` | 1 | How long a finished bet keeps its own screen, in hours or days |
| `settled_unit` | days | `hours` from when the bet settles, or `days` from the day of its game |
| `seconds_per_bet` | 6 | Time per screen, unless it has its own below. A parlay gets at least 3 seconds per leg |
| `live_seconds` | empty | Time per bet while its game is on |
| `upcoming_seconds` | empty | Time per bet before its game |
| `settled_seconds` | empty | Time per finished bet |
| `summary_seconds` | empty | Time per summary screen |
| `breakdown_seconds` | empty | Time per league or bet type screen |
| `max_duration` | 90 | Longest turn, in seconds |
| `live_priority` | off | Show your bets more often while one of your games is on |
| `live_priority_style` | take turns | With `live_priority` on: take turns with the other plugins, or hold the panel |
| `live_update_interval` | 60 | Seconds between live score updates |
| `update_interval` | 1800 | Seconds between checks before a game |

An empty time is the same as `seconds_per_bet`. With long times, raise `max_duration` too:
four live bets at 30 seconds need 120. Screens that don't fit in a turn come first in the next one.
A time for Bet Tracker on LEDMatrix's Rotation page replaces `max_duration`.

**Live priority:** with **Take turns**, your bets come back after each other plugin's turn while
one of your games is on, and never cut another plugin's screen short. A turn starts with a live
bet, unless that left no time for the other screens in the turn before. With **Hold the panel**,
other plugins wait until your games end. If another plugin also has live priority and a live
game, the two alternate, and the rest wait until that game ends.

## Adding bets from a Windows PC

[Bet Tracker for Windows](https://github.com/gkjapo/ledmatrix-bet-tracker-windows) is an app for
this plugin. Pick a game from a list to add a bet, and see your profit, records and settled
bets. Its results need Bet Tracker 1.12.0 or later.

## Using it from your own program

Other programs on your network can add, list and remove bets and read your results through the
LEDMatrix web server.
See [API.md](API.md), and [examples/add_bet.py](examples/add_bet.py) for a small client.

If such a program changes your bets while the settings page is open, the page warns you before
a save that would undo it.

## Where the logos come from

NFL, NBA, MLB and NHL logos come with LEDMatrix. Others are downloaded once from ESPN, which
already supplies the scores, and kept in `assets/plugins/bet-tracker/logos` in the LEDMatrix
folder. They are the versions made for dark backgrounds, because a black logo can't be seen on
the panel. They are kept by team number, because some teams share an abbreviation. You can
delete that folder at any time. Logos belong to their teams. This plugin doesn't include any
logo files; the picture at the top only shows how they look.

## Limits

- No player props, futures, teasers with special rules, or props the score doesn't decide,
  such as the first team to score. You can still enter one with a stake and set **Result** yourself.
- Your sportsbook has the final say. A shortened baseball game, for example, may be
  graded differently there.
- College football covers FBS games.

## Install

On the LEDMatrix web page, open **Plugin Manager**, find **Install from GitHub** and paste
`https://github.com/gkjapo/ledmatrix-bet-tracker`.

For each update, raise `version` in `manifest.json` and add a matching entry at the top of
`versions`.

## Test

```bash
PYTHONPATH=/path/to/LEDMatrix python -m pytest -q
```
