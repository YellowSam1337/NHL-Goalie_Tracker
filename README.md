# NHL Goalie Tracker

A local website with game-by-game and shot-level stats for **every NHL goalie
who has played a regular-season game in 2026–27**.

**Live site:** https://nhlgoalietracker.com/
**Source:** https://github.com/YellowSam1337/NHL-Goalie_Tracker

## How to use it

1. **View the site:** double-click `index.html` (or the desktop shortcut). It opens
   on **Power Rankings**; the nav bar switches to the **League Form Board** and
   **Individual Goalie Stats**.
2. **Update the data:** double-click `run-pipeline.bat`.
   It downloads any games it hasn't seen yet, rebuilds the database, and
   rewrites the files the site reads. Cached downloads make re-runs fast.
3. **Check the data:** double-click `check-data.bat`.
   It audits the database and the exported files against the official box
   scores and prints a PASS / WARN / FAIL report. Nothing to trust — just run
   it and read the result.
4. **Publish it:** double-click `publish.bat`.
   It first fast-forwards to the daily GitHub update, then runs the rebuild and
   the audit, commits, and pushes. The live site rebuilds itself about a minute
   later. It stops without publishing if the audit fails.

## Automatic daily updates

A GitHub Actions workflow (`.github/workflows/update.yml`) keeps the live site
current without this PC being on:

- It runs at **10:00 UTC** (5–6 am Eastern), after the previous night's games
  are final. GitHub may start scheduled runs a few minutes late.
- It downloads any new games and re-checks games from the last **10 days**
  (the NHL keeps correcting events after a game ends), then rebuilds the
  database and site files and runs the same audit as `check-data.bat`. If the
  audit fails, nothing is published and the last good site stays up.
- It commits and pushes the refreshed files; GitHub Pages redeploys about a
  minute later. A quiet day still refreshes the "Data updated" stamp, so expect
  one small commit per run.
- `publish.bat` fast-forwards to these commits first, so a manual update from
  this PC still pushes cleanly.
- You can also start it by hand: **GitHub → Actions → Refresh data → Run
  workflow**.

The workflow commits the files the site serves (`data/index.js`,
`data/goalie-<id>.js`, and the page files). `data/goalie.db` stays a local build
artifact and is refreshed the next time you run `run-pipeline.bat` or
`publish.bat` here.

Two small caveats: GitHub pauses scheduled workflows after 60 days with no
repository activity (the daily data commits keep it active during the season),
and Pages caches files for 10 minutes, so new numbers can take that long to
appear.

## The files

| File / folder | Purpose |
|---|---|
| `index.html` | The power rankings page (full season / last 30 days). The landing page. |
| `board.html` | The league form board page (sortable detail table). |
| `goalies.html` | The individual goalie stats page (tiles, shot maps, game logs). |
| `stats.html` | Static, crawlable 2026-27 goalie stats leaderboard. Generated from `stats_template.html`. |
| `stats_template.html` | Template for the generated stats page. |
| `about.html` | Plain-language explanation of the data, xG model, rankings and accuracy checks. |
| `robots.txt` | Crawler rules and the sitemap location. |
| `sitemap.xml` | The pages search engines should index. |
| `assets/styles.css` | Shared styles for the pages. |
| `data/index.js` | Manifest: every goalie, plus when data was last built. Generated. |
| `data/goalie-<id>.js` | One goalie's games + shots. Generated. |
| `data/goalie.db` | SQLite database with every game, appearance, and shot. Generated locally; git-ignored and not tracked. |
| `run-pipeline.bat` | **The main one.** Rebuilds everything. |
| `check-data.bat` | Audits the data and reports anything that looks wrong. |
| `publish.bat` | Rebuilds, audits, commits, and pushes — the one-click update for the live site. |
| `.github/workflows/update.yml` | Daily cloud refresh that rebuilds and publishes the data without this PC. |
| `pipeline/nhl.py` | Talks to the NHL API and caches responses. |
| `pipeline/collect.py` | Downloads the whole league into the database. |
| `pipeline/export.py` | Writes the per-goalie files the site loads. |
| `pipeline/xg.py` | Builds the expected-goals model. Run it alone to audit it. |
| `pipeline/verify.py` | The audit script behind `check-data.bat`. |

Raw downloaded JSON is cached in `%LOCALAPPDATA%\goalie-tracker-cache`
(outside OneDrive, because it is large). Games from the last 10 days are
re-downloaded on every run so late NHL corrections are applied; older games
come from the cache. Delete that folder to force a full re-download.

## What the site shows

- **Summary tiles:** games played, games started, record, save %, GAA,
  shots faced, goals against (shootouts excluded), expected goals against (xGA),
  goals saved above expected (GSAA), shutouts, times pulled
- **Personal details** in the goalie header — date of birth and age, birthplace,
  height and weight in both imperial and metric, catching hand, and draft details
- **Home / away splits** — the same line for home games, road games, and the total
- **Overtime & shootout** — appearances and **OTW/OTL** records in the
  5-minute 3-on-3 overtime, plus **SOW/SOL** records and a **shootout save %**
  (with attempts faced) in shootouts, kept as separate categories
- **Recent form** — the last 4 games compared with the games *before* them,
  including save %, GAA, high-danger save %, and GSAA/60
- **Consistency** — quality-start rate, strong and soft games, game-to-game
  volatility (std dev of per-game GSAA), and a per-start dot strip
- **Workload** — shots and high-danger shots faced per 60 minutes, high-danger
  share, and his busiest night
- **2026-27 NHL Goalie Stats** (its own page in the nav bar) — a static, crawlable
  sortable table of every goalie with games, starts, wins, losses, overtime losses,
  GAA, save %, goals against and shots faced.
- **League form board** (its own page, reachable from the nav bar) — every goalie
  sorted by how far his last 4 games sit above or below his own baseline. Columns
  show the earlier-games baseline, the last 4 games, and the change for **SV%** and
  **GAA**, plus **GSAA/60** in the window, the change in high-danger save %,
  season-long **QS%**, and **Volatility** so you can rank the league by steadiness.
  The table sits in a fixed-height scroll box with a pinned header, so the page stays
  short. Click a row to open that goalie on the stats page.
- **Power rankings** (its own page) — the league ordered twice, by the **last
  30 days** and by the **full season**, using **GSAA/60 minus one error bar** so
  wild form and small samples give part of their number back. The page explains
  the three inputs at the top and keeps the table lean: rank, goalie, starts, and
  the score. No hand-picked weights.
- **Shot map** — every attempt against the goalie on a half rink. Hover a dot
  for shooter, shot type, distance, strength, and outcome. A **Full season /
  Last 4 games** toggle narrows the map and the tables below it.
- **Danger zones** — save %, xG, and GSAA in high (< 10 ft), medium (10–25 ft),
  and low (25+ ft) danger, using the same range toggle
- **By situation** — save %, xG, and GSAA at 5v5, on the power play, on the
  penalty kill, and against an extra attacker (from the goalie's point of
  view), using the same range toggle
- **Goals against** — every goal with scorer, period, time, distance, and
  strength, in a fixed-height scroll box with a pinned header so long lists
  stay compact
- **Game log** — sortable, with starts, pulls, xGA per game, and fully spelled
  results, in a fixed-height scroll box
- **Rest & back-to-backs** — performance on 2+ days, 1 day, and 0 days
  (consecutive calendar days) of rest, measured from his previous appearance

## Recent form (streaks)

Goalie performance is streaky, so the site measures the **last 4 games** against
the goalie's **own earlier games**:

- The baseline is **all his earlier games this season** (at least 3) and
  **excludes** the last 4. If it included them, a hot streak would drag its own
  average upward and shrink the very gap being measured.
- Save % is **pooled by shots faced**, not averaged per game, so a 40-shot night
  counts more than a 15-shot one.
- **High-danger save %** (shots from inside 10 feet) is tracked separately. That
  is what separates a real run from a lucky one:
  - Save % up but high-danger % flat/down → likely to cool off.
  - Save % down but high-danger % holding → a bounce-back is plausible.
- A reading needs at least 7 appearances (4 in the window + 3 before it), so
  goalies who have barely played are left off the board.

The recent-form card on the goalie page shows the underlying numbers and the
four games themselves, without a hot/cold label. Treat a 4-game window as a
hint, not a forecast. The league form board keeps the same numbers and lets you
sort them. For a ranked list, use Power Rankings.

## Consistency

The Consistency card looks at every start of 20+ minutes and measures the
**value** of each game, not just its save %:

- **Game GSAA** = that game's xGA − GA. Above zero means he stopped more than an
  average goalie would have on the same shots.
- **Quality starts** — share of starts with GSAA above zero.
- **Strong games** — GSAA ≥ +2 (a big night regardless of the result).
- **Soft games** — GSAA ≤ −2 (he cost them).
- **Volatility** — standard deviation of per-game GSAA. Lower is steadier.
  Roughly: under 1.20 is *Steady*, 1.20–1.70 is *Typical*, above 1.70 is
  *High variance*.
- **Best / worst** — his single best and worst game by GSAA.

Volatility is not good or bad on its own. Pair it with quality starts: a steady
goalie can still be below average, and a volatile one can have a high ceiling.
Shootouts are excluded from GSAA, and relief appearances are left out.

## Power rankings

`index.html` orders the league twice — **last 30 days** and **full season** —
using one number:

**Score = GSAA/60 − one error bar**

- **GSAA/60** is the quality part: goals saved above expected per 60 minutes.
- The **error bar** is `(spread of per-game GSAA ÷ √starts) × (60 ÷ average
  minutes per start)`. It is the wobble you would expect from his game-to-game
  spread and sample size alone.
- Subtracting it means a goalie who mixes shutouts with blow-ups, or who has
  only a handful of starts, gives back part of his raw rate. Nobody picked the
  weights; the arithmetic does it.
- **QS%** is not shown; it only breaks ties. It correlates about 0.84 with
  GSAA/60, so weighting it too would count the same signal twice.
- An appearance needs **35% of his team's games** as starts of 20+ minutes, so
  the bar rises by itself as the schedule fills in (about 11 starts right now).
  The 30-day board is independent: a rolling window ending on the latest game in
  the data, needing **6 starts inside that window**, so a hot recent run can
  qualify even before the season sample is there.
- The page itself stays lean: the three inputs are explained at the top, and the
  table shows only rank, goalie, starts, and the score.
- **Negative scores are normal.** They mean below average and/or uncertain, not
  "bad".

Example (early December 2026, season board): Tarasov's raw +0.94 is the best in
the league, but his games swing enough for a ±0.44 error bar, so he scores 0.51.
Ullmark's +0.82 comes with a ±0.24 error bar and scores 0.58 — ahead of Tarasov
once uncertainty is priced in, because Tarasov's number is built on less certain
ground. That is the point of the adjustment.

## Workload

The Workload card measures how much work he faced, using every appearance
(including relief outings):

- **Shots per 60 min** — shots on goal faced per 60 minutes. Pooled by ice time, not
  averaged game by game, so a short relief stint does not count like a full
  start.
- **High-danger shots per 60 min** — high-danger shots (inside 10 feet) faced per 60 minutes.
- **High-danger share** — share of the shots he faced that came from inside 10 feet.
  A high number means the workload is concentrated in dangerous areas.
- **Busiest night** — his single game with the most shots on goal faced.

Shootouts are excluded from shot counts.

## Expected goals (xG) and GSAA

There is no free official xG feed, so the pipeline builds its own model. For
every shot **on goal**, it estimates the probability that shot becomes a goal
(0 to 1) from:

- distance from the net and shooting angle
- shot type (wrist, snap, slap, backhand, tip-in, deflection, wrap-around)
- game state (even strength, power play, shorthanded)
- whether it was a rebound

Those probabilities are added up:

- **xGA** = expected goals against — the goals an average goalie would allow
  on the exact shots this goalie faced.
- **GSAA** = goals saved above expected = **xGA − actual GA**. Positive means
  he stopped more than expected; negative means more went in than expected.

The model is a logistic regression trained on this season's shots on goal, so
league-wide xG and actual goals match by construction (the audit checks this).
It is deliberately simple and transparent — a consistent yardstick, not a
commercial model. It cannot see screens, traffic, pre-shot passes, or goalie
positioning, so treat GSAA as a strong hint rather than a verdict. Run
`python pipeline\xg.py` to print its coefficients and calibration.

## Definitions (important)

| Term | Meaning |
|---|---|
| **GP** | Games the goalie appeared in (started or in relief) |
| **GS** | Games started |
| **Starter / Relief** (in game log) | Whether he began the game or came in for another goalie |
| **Pulled** | Left the game and was **replaced by another goalie** |
| **No decision** (in game log) | Played but was not credited with the win or loss |
| **O** | Overtime or shootout loss (record abbreviation) |
| **OTW / OTL** | Overtime win / overtime loss (decided in 3-on-3 OT) |
| **SOW / SOL** | Shootout win / shootout loss |
| **SO SA / SV%** | Shootout attempts faced (goals + saves) and the resulting save percentage |
| **xGA** | Expected goals against, summed over the shots he faced |
| **GSAA** | Goals saved above expected: xGA minus actual goals against |
| **Danger zones** | High: < 10 ft from the net · Medium: 10–25 ft · Low: 25+ ft |
| **5v5 / PP / PK** | The goalie's team's skater situation: even strength, power play, penalty kill |
| **Extra attacker** | The other team pulled its goalie with no penalty in play (usually 6-on-5). He is outnumbered, but it is not a penalty kill, so it has its own line |
| **4v4 / 3v3 / penalty shot** | Everything else, grouped as one line |
| **Rest** | Days between his appearances: 0 = back-to-back, 1 = one day between, 2+ = two or more |

Save percentage is shown in decimal form (**0.892**), the way analysts and
hockey-reference write it, rather than as a percentage.

The `strength` field used by the xG model is from the **shooter's** point of
view. The situation splits are flipped to the **goalie's** point of view, so a
shot he faces while his team is shorthanded is a **PK** shot, not a PP shot.

**Danger zones** use straight-line distance from the net, which is the same
distance the shot map and xG model use. **Rest** is measured from the goalie's
previous appearance, not the team's schedule; his first game of the season has
no prior appearance and is left out.

**Pulling for an extra attacker does NOT count as "pulled."** The pipeline
tracks which goalie is actually in net, so an empty-net stretch is invisible
to it. A pull is only recorded when a *different goalie* finishes the game.

Edge case worth knowing: a goalie replaced because of injury is counted the
same as one pulled for performance, because the data can't distinguish the
two. If a goalie is pulled and later returns in the same game, only the
goalie who did not finish is flagged.

**Trades:** two goalies in 2026–27 have appeared for two teams. The site shows
the most recent team; each game still lists the actual opponent.

## How the data works

- **Source:** the NHL's public (unofficial) API. It can change without notice.
- **2026–27 regular season only.** Preseason and playoffs are excluded.
- **Shot coordinates** are normalized so the tracked goalie's net is always on
  the right. Teams switch ends, so raw coordinates flip; the pipeline fixes it
  using the end the NHL says the home team was defending on that play
  (`homeTeamDefendingSide`), not by guessing from where the shot was taken.
- **Which goalie:** the API records `goalieInNetId` on each shot, so goalie
  changes mid-game are handled correctly.
- **Empty net:** shots with no goalie in net are excluded (not charged to him).
- **Rebounds** are *inferred*: a shot within 5 seconds of the same team's
  previous shot on goal, with no stoppage in between.
- **"Screen" is not available** in this data. It would require manual video
  review.
- **Shootouts are excluded from shots and the map.** Their goals are not goals
  against (the NHL box score excludes them) and their attempts are logged at a
  fixed spot, so they would be fake dots. They are stored in a separate
  `shootout_shots` table instead, which is used only for the shootout save %.
  That save % counts attempts that reached the goalie (goals + saves); missed
  attempts are ignored, exactly like missed shots elsewhere.
- **Game endings** come from the box score's `gameOutcome.lastPeriodType`
  (`REG`, `OT`, `SO`). A shootout game also plays a 5-minute overtime, but it
  is classified as **SO** only — so the overtime and shootout categories never
  double-count the same game.
- **Long dump-ins are kept, at their true distance.** About 722 shots (1.8%)
  are taken from beyond centre ice, some from 170+ feet. They count in the
  official `shotsAgainst`, so they stay in the totals. The map is a half rink,
  so they are drawn on the centre line; the tooltip shows the real distance.
  None of them are goals. Do **not** delete them to tidy the map — removing
  them would make every save percentage about 2.8% short.
  (Until December 2026 these shots were mirrored onto the near half, so a
  173-foot clear could be stored as a 5-foot chance. That gave them about 28
  expected goals league-wide that they did not deserve. Fixed; the audit now
  re-measures every shot from the raw files.)
- **Accuracy:** the audit in `check-data.bat` reconciles every goalie-game
  against the official box score. As of the latest run: goals matched exactly
  (2,805 vs 2,805) and shots on goal matched within 0.02%
  (25,765 tracked vs 25,760 official). The handful of one-shot differences are
  games where the box score disagrees with itself — its shots-against field
  sits one below the goalie's saves plus goals. In every case the play-by-play
  agrees with the larger number, so the audit reconciles those games against
  saves + goals instead of warning about them. The site keeps the
  published box-score figures for games and save percentages, so those match
  NHL.com; the extra shot only nudges that game's shot-level xGA/GSAA.

## Data quality

`check-data.bat` verifies, without touching the internet:

- every game has goalies, and no team has two starters
- every game on the cached team schedules is present in the database
  (catches a missed download; needs the cache, like the direction checks)
- the index's appearance and shot totals match the database (catches a
  stale or half-finished export)
- every shot has a goalie and coordinates inside the rink
- every stored distance recomputes from its coordinates
- every distance matches the rink direction recorded in the raw play-by-play
  files, and every shot's position agrees with the NHL's zone code (this reads
  the local cache; if the cache is missing the check is skipped with a warning)
- no duplicate shot events
- shots and goals reconcile with the official box scores
- save percentages are possible
- every exported goalie file exists, parses, and matches the manifest
- every shot on goal has an xG value, and every game's xGA equals the sum of
  its shots' xG
- league-wide GSAA nets to about zero (xG and goals are the same closed system)
- every game records how it ended (regulation / overtime / shootout)
- each overtime/shootout game has exactly one overtime loss
- no shootout attempts leaked into the shot data
- shootout attempts are stored only for shootout games, every shootout game
  has attempts for both goalies, and each game's attempts equal saves + goals
- the index's shootout totals match the database
- every shot carries a goalie-perspective situation (5v5 / PP / PK / extra
  attacker / other), extra-attacker shots are kept out of the penalty-kill
  bucket, and 5v5 is the largest bucket

Run it after any pipeline change. A `FAIL` means something is genuinely
broken; a `WARN` is worth reading but may be expected.

## Adding a season later

Edit `pipeline/collect.py`:

```python
SEASONS = ["20262027", "20272028"]
SEASON_LABELS = {"20262027": "2026-27", "20272028": "2027-28"}
```

Do the same in `pipeline/export.py`, then run `run-pipeline.bat`.

## Next steps

- More analytics: score-state splits, starts vs. relief, and a rolling GSAA/60
  line on the consistency strip
- A blog section (optional)
- Publish online (free static hosting)

## Notes

Not affiliated with the NHL. Data is for personal, non-commercial use.
