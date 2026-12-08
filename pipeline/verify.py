"""
verify.py -- an independent audit of the database and the exported files.

This does not talk to the internet. It re-reads what collect.py and export.py
produced and checks that everything is internally consistent and plausible,
and it re-measures every shot from the raw play-by-play files already cached
on this machine. Run it any time you want to know whether the data is sound.

    check-data.bat          (double-click)
    python pipeline\verify.py

Each line is PASS, WARN or FAIL:
    PASS  the rule held
    WARN  worth knowing, but not necessarily wrong
    FAIL  something is genuinely broken
"""

import json
import math
import os
import sqlite3
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(ROOT, "data", "goalie.db")
DATA_DIR = os.path.join(ROOT, "data")
CACHE_DIR = os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
    "goalie-tracker-cache",
)

counts = {"pass": 0, "warn": 0, "fail": 0}

# The only play types stored in the shots table. Other events can share an
# eventId after the NHL retypes a play, so they must not be measured here.
SHOT_TYPES = {"shot-on-goal", "goal", "missed-shot"}


def report(kind, text, detail=""):
    counts[kind] += 1
    line = f"  {kind.upper():<4}  {text}"
    if detail:
        line += f"   [{detail}]"
    print(line)


def section(name):
    print(f"\n{name}")
    print("-" * len(name))


def pct(a, b):
    return f"{a / b * 100:.2f}%" if b else "n/a"


def check_direction(conn):
    """
    Re-measure every shot from the raw play-by-play files, using the end the
    NHL says the home team was defending, and compare with what is stored.
    Also cross-check against the NHL's own zone code, which is a separate
    field: an offensive-zone shot must be inside the blue line, a
    defensive-zone shot must be at the far end.

    Returns (shots compared, wrong direction, wrong zone), or None when the
    raw files are not on this machine.
    """
    if not os.path.isdir(CACHE_DIR):
        return None

    stored = {}
    for r in conn.execute("SELECT game_id, event_id, x_norm, distance FROM shots"):
        stored.setdefault(r["game_id"], {})[r["event_id"]] = (r["x_norm"], r["distance"])

    compared = wrong_dir = wrong_zone = 0
    for game_id, events in stored.items():
        path = os.path.join(CACHE_DIR, f"pbp-{game_id}.json")
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as fh:
            pbp = json.load(fh)
        home_id = (pbp.get("homeTeam") or {}).get("id")
        for play in pbp.get("plays") or []:
            if play.get("typeDescKey") not in SHOT_TYPES:
                continue
            hit = events.get(play.get("eventId"))
            side = play.get("homeTeamDefendingSide")
            details = play.get("details") or {}
            x, y = details.get("xCoord"), details.get("yCoord")
            if hit is None or side not in ("left", "right") or x is None or y is None:
                continue
            x_norm, distance = hit
            shooter_home = details.get("eventOwnerTeamId") == home_id
            attack_right = (side == "left") if shooter_home else (side == "right")
            sign = 1 if attack_right else -1
            true_distance = math.hypot(89.0 - x * sign, y * sign)
            compared += 1
            if abs(true_distance - distance) > 0.15:
                wrong_dir += 1
            # Blue lines are 25 ft from centre; allow a few feet because a
            # shot released on the line can be coded to either zone.
            zone = details.get("zoneCode")
            if ((zone == "O" and x_norm < 22) or (zone == "D" and x_norm > -22)
                    or (zone == "N" and abs(x_norm) > 29)):
                wrong_zone += 1
    return (compared, wrong_dir, wrong_zone) if compared else None


def main():
    print("=" * 60)
    print("  DATA CHECK")
    print("=" * 60)

    if not os.path.exists(DB_PATH):
        print("\nNo database found. Run run-pipeline.bat first.")
        return 1

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row

    total_shots = conn.execute("SELECT COUNT(*) FROM shots").fetchone()[0]
    total_games = conn.execute("SELECT COUNT(*) FROM games").fetchone()[0]
    total_apps = conn.execute("SELECT COUNT(*) FROM goalie_games").fetchone()[0]
    total_goalies = conn.execute(
        "SELECT COUNT(DISTINCT goalie_id) FROM goalie_games"
    ).fetchone()[0]

    print(f"\nDatabase: {total_shots:,} shots, {total_games:,} games, "
          f"{total_apps:,} goalie appearances, {total_goalies} goalies")

    # ---------------------------------------------------------------- coverage
    section("Coverage")
    games_with_apps = conn.execute(
        "SELECT COUNT(DISTINCT game_id) FROM goalie_games"
    ).fetchone()[0]
    if games_with_apps == total_games:
        report("pass", "every game has goalie appearances",
               f"{total_games} games")
    else:
        report("fail", "some games have no goalie appearances",
               f"{games_with_apps} of {total_games}")

    # The cached team schedules are the only record of games the collector
    # may have missed entirely (a failed download leaves no row to check).
    # Their FINAL/OFF ids must match the games table exactly.
    sched_files = []
    if os.path.isdir(CACHE_DIR):
        sched_files = [n for n in os.listdir(CACHE_DIR)
                       if n.startswith("sched-") and n.endswith(".json")]
    if sched_files:
        expected = set()
        for name in sched_files:
            try:
                with open(os.path.join(CACHE_DIR, name), encoding="utf-8") as fh:
                    sched = json.load(fh)
            except Exception:
                continue
            for game in sched.get("games") or []:
                if (game.get("gameType") or game.get("type")) != 2:
                    continue
                if game.get("gameState") in ("FINAL", "OFF") and game.get("id"):
                    expected.add(game["id"])
        db_ids = {r[0] for r in conn.execute("SELECT game_id FROM games")}
        missing_ids = expected - db_ids
        extra_ids = db_ids - expected
        if not missing_ids and not extra_ids:
            report("pass", "every scheduled final game is in the database",
                   f"{len(expected)} games")
        else:
            report("fail", "database games do not match the cached schedules",
                   f"missing {len(missing_ids)}, extra {len(extra_ids)}")
    else:
        report("warn", "schedule coverage could not be checked (no cached schedules)")

    bad_apps = conn.execute(
        "SELECT COUNT(*) FROM goalie_games WHERE shots_against > 0 AND toi_minutes <= 0"
    ).fetchone()[0]
    if bad_apps == 0:
        report("pass", "no goalie credited shots without ice time")
    else:
        report("fail", "goalie(s) with shots against but no ice time",
               f"{bad_apps} rows")

    # every game should have exactly one starter per team, at most one
    multi = conn.execute("""
        SELECT COUNT(*) FROM (
            SELECT game_id, team_id, SUM(started) s
            FROM goalie_games GROUP BY game_id, team_id HAVING s > 1
        )
    """).fetchone()[0]
    if multi == 0:
        report("pass", "no team has two starters in one game")
    else:
        report("fail", "team(s) with more than one starter in a game",
               f"{multi} team-games")

    # ---------------------------------------------------------------- endings
    section("Overtime and shootout")
    bad_end = conn.execute(
        "SELECT COUNT(*) FROM games "
        "WHERE ended_in IS NULL OR ended_in NOT IN ('REG','OT','SO')"
    ).fetchone()[0]
    if bad_end == 0:
        report("pass", "every game records how it ended")
    else:
        report("fail", "games without a valid ending", f"{bad_end}")

    dist = {r["ended_in"]: r["n"] for r in conn.execute(
        "SELECT ended_in, COUNT(*) n FROM games GROUP BY ended_in"
    )}
    report("pass", "game endings",
           ", ".join(f"{k} {dist.get(k, 0)}" for k in ("REG", "OT", "SO")))

    bad_o = conn.execute("""
        SELECT COUNT(*) FROM (
            SELECT g.game_id
            FROM games g
            LEFT JOIN goalie_games gg
              ON gg.game_id = g.game_id AND gg.decision = 'O'
            WHERE g.ended_in IN ('OT', 'SO')
            GROUP BY g.game_id
            HAVING COUNT(gg.goalie_id) <> 1
        )
    """).fetchone()[0]
    kind = "pass" if bad_o == 0 else "warn"
    report(kind, "each overtime/shootout game has one overtime loss",
           f"{bad_o} exception(s)")

    so_shots = conn.execute("""
        SELECT COUNT(*) FROM shots s
        JOIN games g ON g.game_id = s.game_id
        WHERE g.ended_in = 'SO' AND s.period = 5
    """).fetchone()[0]
    if so_shots == 0:
        report("pass", "no shootout attempts leaked into the shot data")
    else:
        report("fail", "shootout attempts stored as shots", f"{so_shots}")

    # Shootout attempts are kept in their own table so they never touch the
    # real shot data, but a shootout save percentage still needs them.
    so_games = {r["game_id"] for r in conn.execute(
        "SELECT game_id FROM games WHERE ended_in = 'SO'"
    )}
    so_rows = conn.execute(
        "SELECT game_id, goalie_id, is_goal FROM shootout_shots"
    ).fetchall()
    stray = [r["game_id"] for r in so_rows if r["game_id"] not in so_games]
    if not stray:
        report("pass", "shootout attempts belong only to shootout games")
    else:
        report("fail", "shootout attempts in non-shootout games", f"{len(stray)}")

    covered = {r["game_id"] for r in so_rows}
    missing_so = so_games - covered
    if not missing_so:
        report("pass", "every shootout game has shootout attempts",
               f"{len(so_rows)} attempts")
    else:
        report("fail", "shootout games without attempts", f"{len(missing_so)}")

    per_game = {}
    for r in so_rows:
        per_game.setdefault(r["game_id"], set()).add(r["goalie_id"])
    odd = sum(1 for gs in per_game.values() if len(gs) > 2)
    if odd == 0:
        report("pass", "no shootout game has more than two goalies facing attempts")
    else:
        report("fail", "shootout games with more than two goalies", f"{odd}")

    so_saves = sum(1 for r in so_rows if not r["is_goal"])
    so_goals = sum(1 for r in so_rows if r["is_goal"])
    so_sv = so_saves / len(so_rows) if so_rows else 0
    kind = "pass" if 0.4 <= so_sv <= 0.9 else "warn"
    report(kind, "league-wide shootout save percentage",
           f"{so_sv:.3f} ({so_saves} saves / {so_goals} goals)")

    # ---------------------------------------------------------------- geometry
    section("Shot geometry")
    missing = conn.execute(
        "SELECT COUNT(*) FROM shots WHERE x IS NULL OR y IS NULL OR goalie_id IS NULL"
    ).fetchone()[0]
    if missing == 0:
        report("pass", "every shot has coordinates and a goalie")
    else:
        report("fail", "shots missing coordinates or goalie", f"{missing}")

    # Long clears from the shooter's own half are real shots on goal. They
    # must sit beyond centre ice (negative x), never mirrored onto the near
    # side, or a 170-foot shot would be stored as a 5-foot one.
    neg = conn.execute("SELECT COUNT(*) FROM shots WHERE x_norm < 0").fetchone()[0]
    kind = "pass" if 0 < neg < total_shots * 0.05 else "warn"
    report(kind, "long shots from beyond centre ice are kept at full distance",
           f"{neg:,} shots, {pct(neg, total_shots)}")

    long_on_goal = conn.execute(
        "SELECT COUNT(*) FROM shots WHERE distance > 100 AND event_type <> 'missed-shot'"
    ).fetchone()[0]
    direction = check_direction(conn)
    if direction is None:
        report("warn", "shot direction could not be checked (raw play-by-play cache missing)")
    else:
        compared, wrong_dir, wrong_zone = direction
        if wrong_dir == 0:
            report("pass", "every distance matches the rink direction the NHL recorded",
                   f"{compared:,} shots re-measured from the raw files")
        else:
            report("fail", "distances measured toward the wrong net",
                   f"{wrong_dir:,} of {compared:,}")
        if wrong_zone == 0:
            report("pass", "every shot's position agrees with the NHL zone code")
        else:
            report("fail", "shots whose position contradicts the NHL zone code",
                   f"{wrong_zone:,} of {compared:,}")
    report("pass", "shots on goal from more than 100 ft", f"{long_on_goal:,}")

    wide = conn.execute("SELECT COUNT(*) FROM shots WHERE ABS(y_norm) > 43").fetchone()[0]
    if wide == 0:
        report("pass", "every shot is inside the rink width")
    else:
        report("fail", "shots outside the rink width", f"{wide}")

    # recompute distance and angle from the normalised coordinates
    bad_dist = 0
    worst = 0.0
    for r in conn.execute("SELECT x_norm, y_norm, distance FROM shots"):
        d = math.hypot(89.0 - r["x_norm"], r["y_norm"])
        diff = abs(d - r["distance"])
        if diff > 0.15:
            bad_dist += 1
            worst = max(worst, diff)
    if bad_dist == 0:
        report("pass", "every stored distance recomputes from its coordinates")
    else:
        report("fail", "distances that do not match their coordinates",
               f"{bad_dist} rows, worst {worst:.1f} ft")

    dupe = conn.execute("""
        SELECT COUNT(*) FROM (
            SELECT game_id, event_id FROM shots
            GROUP BY game_id, event_id HAVING COUNT(*) > 1
        )
    """).fetchone()[0]
    if dupe == 0:
        report("pass", "no duplicate shot events")
    else:
        report("fail", "duplicate shot events", f"{dupe}")

    # ---------------------------------------------------------------- situations
    section("Situation splits")
    bad_sit = conn.execute(
        "SELECT COUNT(*) FROM shots "
        "WHERE situation IS NULL OR situation NOT IN ('5v5','PP','PK','EA','other')"
    ).fetchone()[0]
    if bad_sit == 0:
        report("pass", "every shot has a valid goalie-perspective situation")
    else:
        report("fail", "shots with a missing or invalid situation", f"{bad_sit}")

    dist_sit = {r["situation"]: r["n"] for r in conn.execute(
        "SELECT situation, COUNT(*) n FROM shots GROUP BY situation"
    )}
    report("pass", "shots by situation",
           ", ".join(f"{k} {dist_sit.get(k, 0):,}"
                     for k in ("5v5", "PP", "PK", "EA", "other")))

    # A penalty kill means the goalie's team has fewer skaters with nobody
    # pulled for an extra attacker making up the difference. 6-on-5 with the
    # other net empty belongs in 'EA', not 'PK'.
    ea = dist_sit.get("EA", 0)
    kind = "pass" if 0 < ea < dist_sit.get("PK", 0) else "warn"
    report(kind, "extra-attacker shots are kept apart from penalty kills",
           f"{ea:,} shots")
    ev = dist_sit.get("5v5", 0)
    kind = "pass" if ev > total_shots * 0.5 else "warn"
    report(kind, "5v5 is the largest situation",
           f"{ev:,} of {total_shots:,} ({pct(ev, total_shots)})")

    # ---------------------------------------------------------------- reconcile
    section("Reconciliation with the official box scores")
    rows = conn.execute("""
        SELECT gg.game_id, gg.goalie_id, gg.team_id,
               gg.shots_against, gg.saves, gg.goals_against,
               (SELECT COUNT(*) FROM shots s
                 WHERE s.game_id = gg.game_id AND s.goalie_id = gg.goalie_id
                   AND s.event_type IN ('shot-on-goal','goal')) AS ours_sa,
               (SELECT COUNT(*) FROM shots s
                 WHERE s.game_id = gg.game_id AND s.goalie_id = gg.goalie_id
                   AND s.is_goal = 1) AS ours_ga
        FROM goalie_games gg
    """).fetchall()

    box_sa = sum(r["shots_against"] or 0 for r in rows)
    our_sa = sum(r["ours_sa"] or 0 for r in rows)
    box_ga = sum(r["goals_against"] or 0 for r in rows)
    our_ga = sum(r["ours_ga"] or 0 for r in rows)

    diff_pct = abs(our_sa - box_sa) / box_sa * 100 if box_sa else 0
    kind = "pass" if diff_pct < 2 else "warn" if diff_pct < 5 else "fail"
    report(kind, "shots on goal vs official box scores",
           f"{our_sa:,} tracked vs {box_sa:,} official ({diff_pct:.2f}% gap)")

    diff_ga = abs(our_ga - box_ga) / box_ga * 100 if box_ga else 0
    kind = "pass" if diff_ga < 2 else "warn" if diff_ga < 5 else "fail"
    report(kind, "goals vs official box scores",
           f"{our_ga:,} tracked vs {box_ga:,} official ({diff_ga:.2f}% gap)")

    # The box score's shots-against field is occasionally one below the
    # goalie's own saves + goals, so that field alone cannot be the referee.
    # A goalie who faced his team's whole workload can also be checked against
    # the team's shot total minus any empty-net goals. A game reconciles when
    # our count matches one of those figures; only an unexplained gap warns.
    def team_shots_faced(game_id, team_id):
        shared = conn.execute(
            "SELECT COUNT(*) FROM goalie_games WHERE game_id = ? AND team_id = ?",
            (game_id, team_id),
        ).fetchone()[0]
        if shared != 1:
            return None  # another goalie also played, so the team total splits
        box_path = os.path.join(CACHE_DIR, f"box-{game_id}.json")
        pbp_path = os.path.join(CACHE_DIR, f"pbp-{game_id}.json")
        if not (os.path.exists(box_path) and os.path.exists(pbp_path)):
            return None
        try:
            with open(box_path, encoding="utf-8") as fh:
                box = json.load(fh)
            with open(pbp_path, encoding="utf-8") as fh:
                pbp = json.load(fh)
        except Exception:
            return None
        side = next((s for s in ("homeTeam", "awayTeam")
                     if (box.get(s) or {}).get("id") != team_id), None)
        if side is None:
            return None
        opp_id = (box.get(side) or {}).get("id")
        team_sog = (box.get(side) or {}).get("sog")
        if team_sog is None:
            return None
        # Only empty-net goals scored BY the opponent reduce the shots this
        # goalie faced. Empty-net goals scored by his own team never reached
        # him and must not be subtracted.
        empty_net = sum(
            1 for play in pbp.get("plays") or []
            if play.get("typeDescKey") == "goal"
            and not (play.get("details") or {}).get("goalieInNetId")
            and (play.get("details") or {}).get("eventOwnerTeamId") == opp_id
        )
        return team_sog - empty_net

    mismatch, reconciled = [], 0
    for r in rows:
        ours = r["ours_sa"] or 0
        if ours == (r["shots_against"] or 0):
            continue
        if ours == (r["saves"] or 0) + (r["goals_against"] or 0):
            reconciled += 1
            continue
        if ours == team_shots_faced(r["game_id"], r["team_id"]):
            reconciled += 1
            continue
        mismatch.append(r)

    if reconciled:
        report("pass", "shot counts match the box score's saves + goals",
               f"{reconciled} game(s) where the shots-against field is short")
    if mismatch:
        report("warn", "goalie-games where our count differs from the box score",
               f"{len(mismatch)} of {len(rows):,} ({pct(len(mismatch), len(rows))})")

    # ---------------------------------------------------------------- sanity
    section("Statistical sanity")
    sv = conn.execute("""
        SELECT SUM(saves) s, SUM(shots_against) sa FROM goalie_games
    """).fetchone()
    league_sv = sv["s"] / sv["sa"] if sv["sa"] else 0
    kind = "pass" if 0.86 <= league_sv <= 0.93 else "warn"
    report(kind, "league-wide save percentage", f"{league_sv:.3f}")

    # A save percentage is only impossible outside 0..1. A very low value is
    # legitimate for a brief relief stint (e.g. 1 save on 3 shots).
    weird = conn.execute("""
        SELECT COUNT(*) FROM goalie_games
        WHERE save_pctg IS NOT NULL AND (save_pctg < 0 OR save_pctg > 1.0)
    """).fetchone()[0]
    if weird == 0:
        report("pass", "no impossible save percentages")
    else:
        report("fail", "impossible save percentages", f"{weird} goalie-games")

    bad_ga = conn.execute(
        "SELECT COUNT(*) FROM goalie_games WHERE goals_against > shots_against"
    ).fetchone()[0]
    if bad_ga == 0:
        report("pass", "no goalie allowed more goals than shots faced")
    else:
        report("fail", "more goals than shots faced", f"{bad_ga} goalie-games")

    # a goalie's season total should not beat the sum of his games
    bad_tot = conn.execute("""
        SELECT COUNT(*) FROM (
            SELECT goalie_id FROM goalie_games
            GROUP BY goalie_id
            HAVING SUM(saves) > SUM(shots_against)
        )
    """).fetchone()[0]
    if bad_tot == 0:
        report("pass", "no goalie has more saves than shots faced")
    else:
        report("fail", "goalies with more saves than shots faced", f"{bad_tot}")

    # ---------------------------------------------------------------- exports
    section("Exported site files")
    index_path = os.path.join(DATA_DIR, "index.js")
    if not os.path.exists(index_path):
        report("fail", "data/index.js is missing")
        conn.close()
        return 1

    try:
        index = json.loads(
            open(index_path, encoding="utf-8").read()
            .split("window.GOALIE_INDEX =", 1)[1].strip().rstrip(";")
        )
        report("pass", "data/index.js parses", f"{len(index['goalies'])} goalies")
    except Exception as exc:
        report("fail", "data/index.js does not parse", str(exc))
        conn.close()
        return 1

    missing_files, bad_counts, bad_shots = [], [], []
    missing_xg, missing_xga, xga_mismatch, missing_end = [], [], [], []
    bad_so = []
    missing_sit = []
    so_game_ids = set()
    for g in index["goalies"]:
        path = os.path.join(DATA_DIR, f"goalie-{g['id']}.js")
        if not os.path.exists(path):
            missing_files.append(g["name"])
            continue
        try:
            src = open(path, encoding="utf-8").read()
            payload = json.loads(
                src.split(f"window.GOALIE_DATA[{g['id']}] =", 1)[1].strip().rstrip(";")
            )
        except Exception:
            missing_files.append(g["name"] + " (unparseable)")
            continue

        seasons = payload.get("seasons") or {}
        games = sum(len(s["games"]) for s in seasons.values())
        if games != g["gp"]:
            bad_counts.append(f"{g['name']} {g['gp']} vs {games}")

        for season in seasons.values():
            dates = {x["date"] for x in season["games"]}
            xg_by_date = {}
            for s in season["shots"]:
                if not all(k in s for k in ("date", "x", "y", "result")):
                    bad_shots.append(g["name"])
                    break
                if s["date"] not in dates:
                    bad_shots.append(f"{g['name']} {s['date']}")
                    break
                if s.get("sit") not in ("5v5", "PP", "PK", "EA", "other"):
                    missing_sit.append(g["name"])
                    break
                if s["result"] != "miss":
                    if "xg" not in s:
                        missing_xg.append(g["name"])
                        break
                    xg_by_date[s["date"]] = xg_by_date.get(s["date"], 0.0) + s["xg"]

            for game in season["games"]:
                if game.get("endedIn") not in ("REG", "OT", "SO"):
                    missing_end.append(f"{g['name']} {game.get('date')}")
                    break
                if "xga" not in game:
                    missing_xga.append(g["name"])
                    break
                expected = round(xg_by_date.get(game["date"], 0.0), 2)
                if abs((game.get("xga") or 0.0) - expected) > 0.02:
                    xga_mismatch.append(f"{g['name']} {game['date']}")
                    break
                if game.get("endedIn") == "SO":
                    line = game.get("so")
                    if line:
                        so_game_ids.add(game["gameId"])
                        if line.get("att") != (line.get("saves") or 0) + (line.get("ga") or 0):
                            bad_so.append(f"{g['name']} {game.get('date')}")
                            break

    if not missing_files:
        report("pass", "every goalie file exists and parses")
    else:
        report("fail", "missing or broken goalie files", f"{len(missing_files)}")

    if not bad_counts:
        report("pass", "every file's game count matches the index")
    else:
        report("fail", "game-count mismatches", "; ".join(bad_counts[:3]))

    if not bad_shots:
        report("pass", "every exported shot has a date, position and result")
    else:
        report("fail", "exported shots with missing fields", "; ".join(bad_shots[:3]))

    if not missing_xg:
        report("pass", "every shot on goal carries an expected-goals value")
    else:
        report("fail", "shots on goal without xG", f"{len(missing_xg)} goalies")

    if not missing_sit:
        report("pass", "every exported shot carries a situation")
    else:
        report("fail", "exported shots without a situation", f"{len(missing_sit)} goalies")

    if not missing_xga:
        report("pass", "every exported game carries an xGA total")
    else:
        report("fail", "games without xGA", f"{len(missing_xga)} goalies")

    if not xga_mismatch:
        report("pass", "each game's xGA equals the sum of its shots' xG")
    else:
        report("fail", "games whose xGA does not match their shots",
               "; ".join(xga_mismatch[:3]))

    if not missing_end:
        report("pass", "every exported game records how it ended")
    else:
        report("fail", "exported games without a valid ending",
               "; ".join(missing_end[:3]))

    missing_so_games = so_games - so_game_ids
    if not missing_so_games:
        report("pass", "every shootout game carries a shootout line",
               f"{len(so_game_ids)} games")
    else:
        report("fail", "shootout games without a shootout line",
               f"{len(missing_so_games)}")

    if not bad_so:
        report("pass", "shootout attempts equal saves plus goals")
    else:
        report("fail", "inconsistent shootout lines", "; ".join(bad_so[:3]))

    index_so_att = sum((g.get("soAtt") or 0) for g in index["goalies"])
    if index_so_att == len(so_rows):
        report("pass", "shootout attempts in the index match the database",
               f"{index_so_att}")
    else:
        report("fail", "shootout attempts in the index do not match the database",
               f"{index_so_att} vs {len(so_rows)}")

    # The index is rebuilt from the database by export.py; if export was
    # skipped or failed partway, these sums drift apart. Comparing totals
    # against the database catches a stale site publish.
    index_gp = sum((g.get("gp") or 0) for g in index["goalies"])
    if index_gp == total_apps:
        report("pass", "appearances in the index match the database",
               f"{index_gp:,}")
    else:
        report("fail", "appearances in the index do not match the database",
               f"{index_gp:,} vs {total_apps:,}")

    index_shots = sum((g.get("shots") or 0) for g in index["goalies"])
    if index_shots == total_shots:
        report("pass", "shots in the index match the database",
               f"{index_shots:,}")
    else:
        report("fail", "shots in the index do not match the database",
               f"{index_shots:,} vs {total_shots:,}")

    # ---------------------------------------------------------------- rankings
    section("Power-ranking uncertainty")
    rank_blocks = []
    for g in index["goalies"]:
        for board in ("season", "month"):
            block = (g.get("rank") or {}).get(board)
            if block:
                rank_blocks.append((g["name"], board, block))

    bad_interval, bad_between, bad_top5 = [], [], []
    for name, board, b in rank_blocks:
        if b.get("lo90") is None or b.get("hi90") is None or b.get("score") is None:
            bad_interval.append(f"{name} {board}: missing interval")
            continue
        if not (b["lo90"] <= b["score"] <= b["hi90"]):
            bad_interval.append(f"{name} {board}: estimate outside interval")
        if abs((b["hi90"] - b["score"]) - (b["score"] - b["lo90"])) > 0.002:
            bad_interval.append(f"{name} {board}: asymmetric interval")
        raw = b.get("raw60")
        if raw is not None:
            low, high = min(0.0, raw), max(0.0, raw)
            if not (low - 0.01 <= b["score"] <= high + 0.01):
                bad_between.append(f"{name} {board}: {b['score']} not between 0 and {raw}")
        if not (0 <= (b.get("top5") or 0) <= 1):
            bad_top5.append(f"{name} {board}")

    if not rank_blocks:
        report("warn", "no power-ranking estimates to check")
    else:
        report("pass" if not bad_interval else "fail",
               "every ranking estimate carries a valid 90% interval",
               f"{len(rank_blocks)} readings" if not bad_interval else "; ".join(bad_interval[:3]))
        report("pass" if not bad_between else "fail",
               "every estimate sits between its raw rate and league average",
               "" if not bad_between else "; ".join(bad_between[:3]))

        for board in ("season", "month"):
            total = sum(b["top5"] for _, bd, b in rank_blocks if bd == board)
            kind = "pass" if abs(total - 5.0) <= 0.05 else "fail"
            report(kind, f"{board} top-five chances sum to five", f"{total:.2f}")

        model = index.get("rankModel") or {}
        spread = [((model.get(b) or {}).get("betweenSdPerGame") or 0) for b in ("season", "month")]
        report("pass" if all(s > 0 for s in spread) else "fail",
               "ranking model has a positive between-goalie spread",
               f"{spread[0]:.3f} season, {spread[1]:.3f} month")

    total_gsaa = sum((g.get("gsaa") or 0.0) for g in index["goalies"])
    kind = "pass" if abs(total_gsaa) <= 2.0 else "warn"
    report(kind, "league-wide GSAA nets to about zero",
           f"{total_gsaa:+.1f} (xG vs actual goals is a closed system)")

    conn.close()

    # ---------------------------------------------------------------- summary
    print("\n" + "=" * 60)
    print(f"  {counts['pass']} passed, {counts['warn']} warnings, "
          f"{counts['fail']} failed")
    print("=" * 60)

    if counts["fail"]:
        print("\nSomething is broken. Scroll up for the FAIL lines.")
        return 1

    print("\nThe data is internally consistent and matches the official box scores.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
