"""
collect.py -- download the WHOLE LEAGUE's regular-season shot data.

This replaces the old "tracked goalies" approach. It now:

  1. Lists every regular-season game for every team (both seasons)
  2. Downloads each game's boxscore (for games started / pulled) and
     play-by-play (for every shot)
  3. Stores it all in SQLite

Run it with:  run-pipeline.bat   (or: python pipeline\\collect.py)

Downloads are cached, so re-running only fetches games it hasn't seen.
"""

import datetime as dt
import math
import os
import sqlite3
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nhl import API, cached_json  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(ROOT, "data", "goalie.db")

SEASONS = ["20262027"]
SEASON_LABELS = {"20262027": "2026-27"}

# The NHL retypes, moves and removes events for a while after a game ends.
# Re-download these recent games on every run so those corrections are picked
# up instead of being frozen in the cache forever. Older games never change.
REFRESH_DAYS = 10

TEAMS = [
    "ANA", "BOS", "BUF", "CGY", "CAR", "CHI", "COL", "CBJ",
    "DAL", "DET", "EDM", "FLA", "LAK", "MIN", "MTL", "NSH",
    "NJD", "NYI", "NYR", "OTT", "PHI", "PIT", "SJS", "SEA",
    "STL", "TBL", "TOR", "UTA", "VAN", "VGK", "WSH", "WPG",
]

SHOT_TYPES = {"shot-on-goal", "goal", "missed-shot"}
STOPPAGES = {"faceoff", "stoppage", "period-start", "period-end", "game-end"}
PLAYED_STATES = {"FINAL", "OFF"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
    game_id        INTEGER PRIMARY KEY,
    game_date      TEXT,
    season         TEXT,
    home_team_id   INTEGER,
    home_abbrev    TEXT,
    away_team_id   INTEGER,
    away_abbrev    TEXT,
    home_score     INTEGER,
    away_score     INTEGER,
    ended_in       TEXT
);

CREATE TABLE IF NOT EXISTS goalie_games (
    game_id        INTEGER NOT NULL,
    goalie_id      INTEGER NOT NULL,
    game_date      TEXT,
    season         TEXT,
    team_id        INTEGER,
    team_abbrev    TEXT,
    opponent_abbrev TEXT,
    is_home        INTEGER,
    started        INTEGER,
    pulled         INTEGER,
    decision       TEXT,
    toi_minutes    REAL,
    shots_against  INTEGER,
    goals_against  INTEGER,
    saves          INTEGER,
    save_pctg      REAL,
    PRIMARY KEY (game_id, goalie_id)
);

CREATE TABLE IF NOT EXISTS shots (
    game_id           INTEGER NOT NULL,
    event_id          INTEGER NOT NULL,
    game_date         TEXT,
    season            TEXT,
    game_type         INTEGER,
    period            INTEGER,
    time_in_period    TEXT,
    seconds_in_period INTEGER,
    event_type        TEXT,
    team_id           INTEGER,
    team_abbrev       TEXT,
    opponent_abbrev   TEXT,
    is_home           INTEGER,
    goalie_id         INTEGER,
    shooter_id        INTEGER,
    shooter_name      TEXT,
    assist1_name      TEXT,
    assist2_name      TEXT,
    shot_type         TEXT,
    x                 REAL,
    y                 REAL,
    x_norm            REAL,
    y_norm            REAL,
    distance          REAL,
    angle             REAL,
    strength          TEXT,
    is_rebound        INTEGER,
    is_goal           INTEGER,
    situation         TEXT,
    PRIMARY KEY (game_id, event_id)
);

-- Shootout attempts live in their own table. They are not real shots (the
-- NHL box score excludes them from goals against and shots against), but a
-- shootout save percentage is still meaningful, so we keep them separate
-- rather than dropping them entirely.
CREATE TABLE IF NOT EXISTS shootout_shots (
    game_id         INTEGER NOT NULL,
    event_id        INTEGER NOT NULL,
    game_date       TEXT,
    season          TEXT,
    goalie_id       INTEGER,
    shooter_id      INTEGER,
    shooter_name    TEXT,
    team_id         INTEGER,
    team_abbrev     TEXT,
    opponent_abbrev TEXT,
    is_goal         INTEGER,
    PRIMARY KEY (game_id, event_id)
);

CREATE INDEX IF NOT EXISTS idx_shots_goalie ON shots (goalie_id, season);
CREATE INDEX IF NOT EXISTS idx_gg_goalie ON goalie_games (goalie_id, season);
CREATE INDEX IF NOT EXISTS idx_so_goalie ON shootout_shots (goalie_id, season);
"""

INSERT_GAME = """
INSERT OR REPLACE INTO games
    (game_id, game_date, season, home_team_id, home_abbrev, away_team_id,
     away_abbrev, home_score, away_score, ended_in)
VALUES (?,?,?,?,?,?,?,?,?,?)
"""

INSERT_GOALIE_GAME = """
INSERT OR REPLACE INTO goalie_games VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
"""

INSERT_SHOT = """
INSERT OR REPLACE INTO shots VALUES (
    ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?
)
"""

INSERT_SHOOTOUT = """
INSERT OR REPLACE INTO shootout_shots VALUES (?,?,?,?,?,?,?,?,?,?,?)
"""


# ---------------------------------------------------------------- helpers

def seconds_of(time_str):
    if not time_str:
        return 0
    try:
        mins, secs = str(time_str).split(":")
        return int(mins) * 60 + int(secs)
    except (ValueError, AttributeError):
        return 0


def normalize(x, y, attack_right):
    """
    Teams switch ends; rotate the rink so the net being shot at is on the
    right (+x). A shot from the shooter's own half keeps a negative x, because
    it really is that far from the net.
    """
    if attack_right:
        return x, y
    return -x, -y


def attacking_right(play, details, shooting_is_home):
    """
    Which way the shooting team is going. The NHL records the end the home
    team defends on every play, so this is exact. Only if that field is
    missing do we fall back to the zone code and the sign of x.
    """
    side = play.get("homeTeamDefendingSide")
    if side in ("left", "right"):
        return (side == "left") if shooting_is_home else (side == "right")
    near_half = (details.get("xCoord") or 0) >= 0
    if details.get("zoneCode") == "D":   # shot from the shooter's own zone
        return not near_half
    return near_half


def strength_of(situation_code, shooting_is_home):
    """'1551' -> 5-on-5. '1560' -> home net empty."""
    if not situation_code or len(situation_code) != 4:
        return "EV"
    try:
        away_goalie, away_skaters, home_skaters, home_goalie = (int(c) for c in situation_code)
    except ValueError:
        return "EV"
    if shooting_is_home:
        for_sk, against_sk, for_g, against_g = home_skaters, away_skaters, home_goalie, away_goalie
    else:
        for_sk, against_sk, for_g, against_g = away_skaters, home_skaters, away_goalie, home_goalie
    if against_g == 0:
        return "EN"
    # Extra attacker: the shooting team's own goalie is out, so one of their
    # skaters is the sixth man, not a power-play skater. Judge the advantage
    # on the remaining skaters, exactly as situation_of does from the other
    # side. A pure 6-on-5 is even strength for xG purposes, not a power play.
    base = for_sk - 1 if for_g == 0 else for_sk
    if base > against_sk:
        return "PP"
    if base < against_sk:
        return "SH"
    return "EV"


def situation_of(situation_code, shooting_is_home):
    """
    The *goalie's* situation, not the shooter's. The existing `strength` field
    is from the shooting team's point of view, which is what the xG model
    wants; this field flips it so a shot faced on the penalty kill is 'PK'.

    '5v5' is exactly five skaters a side. Even strength at 4v4 or 3v3 is
    'other' so the 5v5 bucket stays honest.

    'EA' is the extra attacker: the shooters have pulled their own goalie
    while the teams are otherwise even (usually 6-on-5 late in a game). The
    goalie's team is outnumbered but nobody is in the penalty box, so it is
    not a penalty kill. Penalty shots are 'other'.
    """
    if not situation_code or len(situation_code) != 4:
        return "other"
    try:
        away_goalie, away_skaters, home_skaters, home_goalie = (int(c) for c in situation_code)
    except ValueError:
        return "other"
    if shooting_is_home:
        for_sk, against_sk, for_goalie = home_skaters, away_skaters, home_goalie
    else:
        for_sk, against_sk, for_goalie = away_skaters, home_skaters, away_goalie
    if against_sk == 0:
        return "other"    # penalty shot
    if for_goalie == 0:
        # One of the shooters' skaters is the extra attacker. Leave him out to
        # see whether a penalty is also in play.
        base = for_sk - 1
        if base > against_sk:
            return "PK"
        if base < against_sk:
            return "PP"
        return "EA"
    if for_sk == 5 and against_sk == 5:
        return "5v5"
    if for_sk > against_sk:
        return "PK"   # the goalie's team is shorthanded
    if for_sk < against_sk:
        return "PP"   # the goalie's team has the man advantage
    return "other"    # 4v4, 3v3, etc.


def ordered_plays(pbp):
    plays = pbp.get("plays") or []
    plays.sort(key=lambda p: (
        (p.get("periodDescriptor") or {}).get("number", 0),
        seconds_of(p.get("timeInPeriod")),
    ))
    return plays


def goalie_sequence(plays, home_id, away_id):
    """
    Ordered list of goalies who appeared in net for each team, inferred from
    who was in net when a shot was faced. Empty-net stretches are skipped,
    so pulling a goalie for an extra attacker is NOT counted as a pull.
    """
    seq = {home_id: [], away_id: []}
    for play in plays:
        if play.get("typeDescKey") not in ("shot-on-goal", "goal"):
            continue
        # The shootout is not a real goalie change (or a real shot).
        if (play.get("periodDescriptor") or {}).get("periodType") == "SO":
            continue
        details = play.get("details") or {}
        goalie = details.get("goalieInNetId")
        owner = details.get("eventOwnerTeamId")
        if not goalie or owner is None:
            continue
        defending = away_id if owner == home_id else home_id
        if defending not in seq:
            continue
        bucket = seq[defending]
        if not bucket or bucket[-1] != goalie:
            bucket.append(goalie)
    return seq


# ---------------------------------------------------------------- fetch

def list_games(season):
    """Every regular-season game that has been played, from team schedules."""
    found = {}
    failed = []
    for team in TEAMS:
        try:
            data = cached_json(
                f"sched-{team}-{season}.json",
                f"{API}/club-schedule-season/{team}/{season}",
                max_age_seconds=600,  # re-check often so new games are found
            )
        except Exception as exc:
            print(f"   schedule {team} {season} failed: {exc}")
            failed.append(team)
            continue
        for game in data.get("games") or []:
            game_type = game.get("gameType") or game.get("type")
            if game_type != 2:
                continue
            if game.get("gameState") not in PLAYED_STATES:
                continue
            found[game["id"]] = game.get("gameDate")
    if failed:
        # A missing team's schedule silently drops that team's games. Fail the
        # run instead; the cached schedules are only 10 minutes old, so a
        # retry moments later will usually succeed.
        raise RuntimeError(
            f"schedule download failed for: {', '.join(failed)}")
    return found


def boxscore(game_id, max_age_seconds=None):
    return cached_json(
        f"box-{game_id}.json",
        f"{API}/gamecenter/{game_id}/boxscore",
        max_age_seconds=max_age_seconds,
    )


def play_by_play(game_id, max_age_seconds=None):
    return cached_json(
        f"pbp-{game_id}.json",
        f"{API}/gamecenter/{game_id}/play-by-play",
        max_age_seconds=max_age_seconds,
    )


# ---------------------------------------------------------------- per game

def collect_game(conn, game_id, season, game_date):
    # Re-download recent games so the NHL's later corrections are applied.
    max_age = None
    try:
        played = dt.date.fromisoformat(game_date)
        today = dt.datetime.now(dt.timezone.utc).date()
        if played >= today - dt.timedelta(days=REFRESH_DAYS):
            max_age = 0
    except (TypeError, ValueError):
        pass

    box = boxscore(game_id, max_age_seconds=max_age)
    pbp = play_by_play(game_id, max_age_seconds=max_age)

    home = box.get("homeTeam") or {}
    away = box.get("awayTeam") or {}
    home_id, away_id = home.get("id"), away.get("id")

    plays = ordered_plays(pbp)
    seq = goalie_sequence(plays, home_id, away_id)

    # How the game ended: regulation, the 5-minute 3-on-3 overtime, or a
    # shootout. A shootout game also has an overtime period, so this records
    # the *decisive* period and keeps the two categories from double-counting.
    ended_in = (box.get("gameOutcome") or {}).get("lastPeriodType")
    if ended_in not in ("REG", "OT", "SO"):
        types = {(p.get("periodDescriptor") or {}).get("periodType") for p in plays}
        ended_in = "SO" if "SO" in types else "OT" if "OT" in types else "REG"

    # Rebuild this game's rows from scratch. The NHL sometimes retypes or
    # removes an event after it is first published; INSERT OR REPLACE would
    # leave the old shot row behind, pointing at an event that no longer
    # exists. Clearing first keeps the database faithful to the current file.
    conn.execute("DELETE FROM goalie_games WHERE game_id = ?", (game_id,))
    conn.execute("DELETE FROM shots WHERE game_id = ?", (game_id,))
    conn.execute("DELETE FROM shootout_shots WHERE game_id = ?", (game_id,))

    conn.execute(INSERT_GAME, (
        game_id,
        box.get("gameDate"),
        season,
        home_id, home.get("abbrev"),
        away_id, away.get("abbrev"),
        home.get("score"),
        away.get("score"),
        ended_in,
    ))

    # --- goalie appearances (games started, pulled) ---
    appearances = []
    stats = box.get("playerByGameStats") or {}

    for side, team, opponent in (
        ("homeTeam", home, away),
        ("awayTeam", away, home),
    ):
        goalies = (stats.get(side) or {}).get("goalies") or []
        used = []
        for g in goalies:
            toi_minutes = round(seconds_of(g.get("toi")) / 60.0, 2)
            if toi_minutes <= 0:
                continue  # dressed but never played
            used.append({
                "goalie_id": g.get("playerId"),
                "toi": toi_minutes,
                "started": 1 if g.get("starter") else 0,
                "decision": g.get("decision"),
                "sa": g.get("shotsAgainst") or 0,
                "ga": g.get("goalsAgainst") or 0,
                "saves": g.get("saves") or 0,
                "sv": g.get("savePctg"),
            })

        if used:
            team_seq = seq.get(team.get("id")) or []
            finisher = team_seq[-1] if team_seq else None
            for g in used:
                # A goalie counts as pulled if he left the game and someone
                # else finished it. Extra-attacker pulls never appear here.
                if len(used) == 1:
                    pulled = 0
                elif finisher is not None:
                    pulled = 0 if g["goalie_id"] == finisher else 1
                else:
                    pulled = 0 if g["started"] else 1

                appearances.append((
                    game_id, g["goalie_id"], box.get("gameDate"), season,
                    team.get("id"), team.get("abbrev"), opponent.get("abbrev"),
                    1 if side == "homeTeam" else 0,
                    g["started"], pulled, g["decision"], g["toi"],
                    g["sa"], g["ga"], g["saves"], g["sv"],
                ))

    conn.executemany(INSERT_GOALIE_GAME, appearances)

    # --- shots ---
    home_abbrev = home.get("abbrev")
    away_abbrev = away.get("abbrev")
    names = {}
    for spot in pbp.get("rosterSpots") or []:
        first = (spot.get("firstName") or {}).get("default", "")
        last = (spot.get("lastName") or {}).get("default", "")
        names[spot.get("playerId")] = f"{first} {last}".strip()

    rows = []
    last_shot_at = {}

    for play in plays:
        event_type = play.get("typeDescKey")
        if event_type in STOPPAGES:
            last_shot_at.clear()
            continue
        if event_type not in SHOT_TYPES:
            continue

        details = play.get("details") or {}
        x, y = details.get("xCoord"), details.get("yCoord")
        if x is None or y is None:
            continue

        # Skip the shootout. Its "goals" are not goals against (the NHL box
        # score excludes them) and its attempts are logged at a fixed spot in
        # front of the net, so they would be fake dots on the map.
        if (play.get("periodDescriptor") or {}).get("periodType") == "SO":
            continue

        team_id = details.get("eventOwnerTeamId")
        goalie_id = details.get("goalieInNetId")
        if team_id is None or not goalie_id:
            continue

        period = (play.get("periodDescriptor") or {}).get("number", 0)
        secs = seconds_of(play.get("timeInPeriod"))
        shooter_id = details.get("shootingPlayerId") or details.get("scoringPlayerId")
        is_goal = 1 if event_type == "goal" else 0

        is_rebound = 0
        if event_type in ("shot-on-goal", "goal"):
            previous = last_shot_at.get(team_id)
            if previous is not None and 0 <= secs - previous <= 5:
                is_rebound = 1
            last_shot_at[team_id] = secs

        is_home = 1 if team_id == home_id else 0
        x_norm, y_norm = normalize(x, y, attacking_right(play, details, is_home == 1))

        rows.append((
            game_id, play.get("eventId") or (period * 10000 + secs),
            box.get("gameDate"), season, 2, period, play.get("timeInPeriod"), secs,
            event_type, team_id,
            home_abbrev if is_home else away_abbrev,
            away_abbrev if is_home else home_abbrev,
            is_home, goalie_id, shooter_id,
            names.get(shooter_id, ""),
            names.get(details.get("assist1PlayerId"), ""),
            names.get(details.get("assist2PlayerId"), ""),
            details.get("shotType") or "unknown",
            x, y, round(x_norm, 1), round(y_norm, 1),
            round(math.hypot(89.0 - x_norm, y_norm), 2),
            round(math.degrees(math.atan2(y_norm, 89.0 - x_norm)), 1),
            strength_of(play.get("situationCode"), is_home == 1),
            is_rebound, is_goal,
            situation_of(play.get("situationCode"), is_home == 1),
        ))

    conn.executemany(INSERT_SHOT, rows)

    # --- shootout attempts (kept apart from real shots) ---
    # Only attempts that reached the goalie count toward a shootout save
    # percentage: a goal or a shot on goal. Missed attempts are ignored, just
    # like a missed shot is ignored in the normal save percentage.
    so_rows = []
    for play in plays:
        if (play.get("periodDescriptor") or {}).get("periodType") != "SO":
            continue
        event_type = play.get("typeDescKey")
        if event_type not in ("shot-on-goal", "goal"):
            continue
        details = play.get("details") or {}
        goalie_id = details.get("goalieInNetId")
        team_id = details.get("eventOwnerTeamId")
        if not goalie_id or team_id is None:
            continue
        shooter_id = details.get("shootingPlayerId") or details.get("scoringPlayerId")
        is_home = 1 if team_id == home_id else 0
        so_rows.append((
            game_id,
            play.get("eventId") or (900000 + len(so_rows)),
            box.get("gameDate"), season,
            goalie_id, shooter_id, names.get(shooter_id, ""), team_id,
            home_abbrev if is_home else away_abbrev,
            away_abbrev if is_home else home_abbrev,
            1 if event_type == "goal" else 0,
        ))
    conn.executemany(INSERT_SHOOTOUT, so_rows)

    return len(appearances), len(rows)


# ---------------------------------------------------------------- main

def main():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.executescript(SCHEMA)

    # Older databases predate ended_in; add the column in place so a rebuild
    # is not required.
    columns = {row[1] for row in conn.execute("PRAGMA table_info(games)")}
    if "ended_in" not in columns:
        conn.execute("ALTER TABLE games ADD COLUMN ended_in TEXT")
        conn.commit()

    shot_columns = {row[1] for row in conn.execute("PRAGMA table_info(shots)")}
    if "situation" not in shot_columns:
        conn.execute("ALTER TABLE shots ADD COLUMN situation TEXT")
        conn.commit()

    for season in SEASONS:
        print(f"== {SEASON_LABELS[season]} ==")
        try:
            games = list_games(season)
        except RuntimeError as exc:
            print(f"   {exc}")
            print("Stopping: publishing a partial season would be worse than "
                  "publishing nothing. Run again in a few minutes.")
            conn.close()
            sys.exit(1)
        print(f"   {len(games)} regular-season games to process")

        started = time.time()
        failed_games = []
        for i, (game_id, date) in enumerate(sorted(games.items()), 1):
            try:
                n_goalies, n_shots = collect_game(conn, game_id, season, date)
                conn.commit()
            except Exception as exc:
                conn.rollback()
                print(f"   game {game_id} failed: {exc}")
                failed_games.append(game_id)
                continue

            if i % 25 == 0 or i == len(games):
                elapsed = time.time() - started
                rate = elapsed / i
                remaining = (len(games) - i) * rate
                print(f"   [{i}/{len(games)}] {date}  "
                      f"{n_goalies} goalies, {n_shots} shots  "
                      f"(~{remaining/60:.0f} min left)")

    total_shots = conn.execute("SELECT COUNT(*) FROM shots").fetchone()[0]
    total_apps = conn.execute("SELECT COUNT(*) FROM goalie_games").fetchone()[0]
    total_goalies = conn.execute("SELECT COUNT(DISTINCT goalie_id) FROM goalie_games").fetchone()[0]
    print(f"\nDone. {total_shots} shots, {total_apps} goalie appearances, "
          f"{total_goalies} goalies.")
    conn.close()

    if failed_games:
        print(f"\nFAILED: {len(failed_games)} game(s) did not download "
              f"({', '.join(str(g) for g in failed_games)}).")
        print("Stopping with an error so nothing partial is published. "
              "Run again in a few minutes.")
        sys.exit(1)
    if not total_apps:
        print("\nFAILED: no appearances were collected at all.")
        sys.exit(1)


if __name__ == "__main__":
    main()
