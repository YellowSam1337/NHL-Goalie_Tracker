"""
export.py -- write the files the website reads.

Output:
  data/index.js        -> window.GOALIE_INDEX   (manifest: who exists)
  data/goalie-<id>.js  -> window.GOALIE_DATA[id] (games + shots for one goalie)

The site loads index.js first, then pulls one goalie file at a time. That
keeps the page fast even with 100+ goalies.
"""

import heapq
import json
import math
import os
import random
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nhl import player_landing  # noqa: E402
import xg  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(ROOT, "data", "goalie.db")
OUT_DIR = os.path.join(ROOT, "data")

SEASON_LABELS = {"20262027": "2026-27"}


def write_js(path, content):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)


FORM_WINDOW = 4      # games in the "recent" window
FORM_MIN_PRIOR = 3   # need at least this many earlier games for a baseline
CONS_MIN_STARTS = 5  # starts needed before a consistency reading is shown
RANK_MONTH_DAYS = 30         # rolling window for the recent power ranking
RANK_MONTH_MIN_STARTS = 6    # starts needed inside that window to qualify
RANK_SEASON_SHARE = 0.35     # share of his team's games needed as starts

# Empirical-Bayes ranking layer. The observed GSAA rate is pulled toward the
# league average by its sample size and game-to-game spread; the 90% interval
# and top-5 probability come from the resulting posterior.
Z90 = 1.6448536269514722
TOP_N = 5
TOP_DRAWS = 40000
VAR_FLOOR = 0.25
VAR_PRIOR_DF = 5


def _pooled_sv(games):
    sa = sum(g["sa"] or 0 for g in games)
    saves = sum(g["saves"] or 0 for g in games)
    return (saves / sa) if sa else None


def _gaa(games):
    ga = sum(g["ga"] or 0 for g in games)
    toi = sum(g["toi"] or 0 for g in games)
    return (ga * 60.0 / toi) if toi else None


def _high_danger_sv(shots, dates):
    """Save % on shots from inside 10 feet, limited to the given game dates."""
    attempts = [
        s for s in shots
        if s["date"] in dates and s["result"] != "miss" and (s["distance"] or 99) < 10
    ]
    if not attempts:
        return None
    goals = sum(1 for s in attempts if s["result"] == "goal")
    return (len(attempts) - goals) / len(attempts)


def compute_form(games, shots):
    """
    Recent window vs. everything BEFORE it.

    The baseline deliberately excludes the window: if the last 4 games were
    part of the average, a hot streak would drag its own baseline upward and
    hide the very gap we are measuring.
    """
    ordered = sorted(games, key=lambda g: g["date"])
    if len(ordered) < FORM_WINDOW + FORM_MIN_PRIOR:
        return None

    recent = ordered[-FORM_WINDOW:]
    prior = ordered[:-FORM_WINDOW]

    recent_dates = {g["date"] for g in recent}
    prior_dates = {g["date"] for g in prior}

    sv_recent, sv_prior = _pooled_sv(recent), _pooled_sv(prior)
    gaa_recent, gaa_prior = _gaa(recent), _gaa(prior)
    hd_recent = _high_danger_sv(shots, recent_dates)
    hd_prior = _high_danger_sv(shots, prior_dates)

    def _xga(dates):
        return sum(
            s.get("xg") or 0.0 for s in shots
            if s["date"] in dates and s["result"] != "miss"
        )

    ga_recent = sum(g["ga"] or 0 for g in recent)
    ga_prior = sum(g["ga"] or 0 for g in prior)
    toi_recent = sum(g["toi"] or 0 for g in recent)
    toi_prior = sum(g["toi"] or 0 for g in prior)
    gsaa60 = ((_xga(recent_dates) - ga_recent) * 60.0 / toi_recent) if toi_recent else None
    gsaa60_base = ((_xga(prior_dates) - ga_prior) * 60.0 / toi_prior) if toi_prior else None

    def delta(a, b):
        if a is None or b is None:
            return None
        return round(a - b, 4)

    return {
        "window": FORM_WINDOW,
        "priorGames": len(prior),
        "sv": None if sv_recent is None else round(sv_recent, 4),
        "svBase": None if sv_prior is None else round(sv_prior, 4),
        "svDelta": delta(sv_recent, sv_prior),
        "gaa": None if gaa_recent is None else round(gaa_recent, 2),
        "gaaBase": None if gaa_prior is None else round(gaa_prior, 2),
        "hd": None if hd_recent is None else round(hd_recent, 4),
        "hdBase": None if hd_prior is None else round(hd_prior, 4),
        "hdDelta": delta(hd_recent, hd_prior),
        "gsaa60": None if gsaa60 is None else round(gsaa60, 3),
        "gsaa60Base": None if gsaa60_base is None else round(gsaa60_base, 3),
        "gsaa60Delta": delta(gsaa60, gsaa60_base),
        "saWindow": sum(g["sa"] or 0 for g in recent),
        "toiWindow": round(sum(g["toi"] or 0 for g in recent), 1),
        "recent": [
            {
                "date": g["date"],
                "opp": g["opp"],
                "home": g["home"],
                "decision": g["decision"],
                "endedIn": g.get("endedIn"),
                "pulled": g.get("pulled"),
                "sa": g["sa"],
                "ga": g["ga"],
                "xga": g.get("xga"),
                "sv": g["sv"],
            }
            for g in recent
        ],
    }


def compute_consistency(games):
    """
    Season-long steadiness from per-start GSAA (xGA - GA).

    Starts only, 20+ minutes. Shootouts never enter GSAA. Returns None when
    there are too few starts for a meaningful reading, so the board can show
    a dash instead of a misleading number.
    """
    starts = [
        g for g in games
        if g.get("started") and g.get("xga") is not None and (g.get("toi") or 0) >= 20
    ]
    n = len(starts)
    if n < CONS_MIN_STARTS:
        return None

    vals = [g["xga"] - (g["ga"] or 0) for g in starts]
    mean = sum(vals) / n
    sd = (sum((v - mean) ** 2 for v in vals) / n) ** 0.5
    return {
        "n": n,
        "qs": round(sum(1 for v in vals if v > 0) / n, 4),
        "strong": round(sum(1 for v in vals if v >= 2) / n, 4),
        "soft": round(sum(1 for v in vals if v <= -2) / n, 4),
        "mean": round(mean, 2),
        "sd": round(sd, 2),
        "best": round(max(vals), 1),
        "worst": round(min(vals), 1),
    }


def _starts(games, cutoff=None):
    starts = [
        g for g in games
        if g.get("started") and g.get("xga") is not None
        and (g.get("toi") or 0) >= 20
    ]
    if cutoff is not None:
        starts = [g for g in starts if (g.get("date") or "") >= cutoff]
    return starts


def _start_summary(starts):
    n = len(starts)
    toi = sum(g.get("toi") or 0 for g in starts)
    if not n or not toi:
        return None
    vals = [(g.get("xga") or 0.0) - (g.get("ga") or 0) for g in starts]
    mean = sum(vals) / n
    var = sum((v - mean) ** 2 for v in vals) / (n - 1) if n > 1 else None
    sa = sum(g.get("sa") or 0 for g in starts)
    saves = sum(g.get("saves") or 0 for g in starts)
    return {
        "n": n,
        "toi": toi,
        "mean_toi": toi / n,
        "mean": mean,
        "var": var,
        "sd": math.sqrt(var) if var is not None else None,
        "gsaa": sum(vals),
        "gsaa60": sum(vals) * 60.0 / toi,
        "qs": sum(1 for v in vals if v > 0) / n,
        "sv": saves / sa if sa else None,
        "sa": sa,
    }


def _stabilized_var(summary, pooled_var):
    """Pull a short run's game-to-game variance toward the league value."""
    n = summary["n"]
    var = summary["var"] if summary["var"] is not None else pooled_var
    var = ((n - 1) * var + VAR_PRIOR_DF * pooled_var) / (n - 1 + VAR_PRIOR_DF)
    return max(var, VAR_FLOOR)


def _fit_prior(summaries):
    """
    Normal-normal empirical Bayes by marginal maximum likelihood.

    The prior is centered at zero: GSAA is xGA minus goals and the league total
    is zero by construction, so zero is the average goalie. Estimating a mean
    from the qualifiers alone would push every score above zero. Only the
    between-goalie spread is estimated from the data.
    """
    var_parts = [(s["n"] - 1) * s["var"] for s in summaries if s["var"] is not None]
    df = sum(s["n"] - 1 for s in summaries if s["var"] is not None)
    pooled_var = sum(var_parts) / df if df else 1.0
    sigma2 = [_stabilized_var(s, pooled_var) for s in summaries]
    means = [s["mean"] for s in summaries]
    ns = [s["n"] for s in summaries]

    def profile(tau2):
        ll = 0.0
        for i in range(len(ns)):
            v = sigma2[i] / ns[i] + tau2
            ll += -0.5 * math.log(2 * math.pi * v)
            ll -= 0.5 * means[i] ** 2 / v
        return ll

    best = None
    for k in range(121):
        tau2 = 10 ** (-4 + (math.log10(4.0) + 4) * k / 120)
        ll = profile(tau2)
        if best is None or ll > best[0]:
            best = (ll, tau2)
    lo = max(1e-6, best[1] / 2)
    hi = best[1] * 2
    for k in range(81):
        tau2 = lo + (hi - lo) * k / 80
        ll = profile(tau2)
        if ll > best[0]:
            best = (ll, tau2)
    return 0.0, max(best[1], 1e-6), pooled_var, sigma2


def _rank_block(summary, mu, tau2, sigma2, top5=None):
    n = summary["n"]
    precision = 1.0 / tau2 + n / sigma2
    post_mean = (mu / tau2 + n * summary["mean"] / sigma2) / precision
    post_sd = math.sqrt(1.0 / precision)
    scale = 60.0 / summary["mean_toi"]
    score = post_mean * scale
    half = Z90 * post_sd * scale
    sd = summary["sd"] if summary["sd"] is not None else math.sqrt(sigma2)
    se60 = (sd / math.sqrt(n)) * scale
    return {
        "n": n,
        "toi": round(summary["toi"], 1),
        "gsaa": round(summary["gsaa"], 1),
        "gsaa60": round(summary["gsaa60"], 3),
        "raw60": round(summary["gsaa60"], 3),
        "sd": round(summary["sd"], 2) if summary["sd"] is not None else None,
        "se60": round(se60, 3),
        "score": round(score, 3),
        "postSd60": round(post_sd * scale, 3),
        "lo90": round(score - half, 3),
        "hi90": round(score + half, 3),
        "top5": top5,
        "qs": round(summary["qs"], 4),
        "sv": round(summary["sv"], 4) if summary["sv"] is not None else None,
        "sa": int(summary["sa"]),
    }


def _assign_top5(blocks):
    """Monte Carlo probability that each goalie's true rate is top five."""
    m = len(blocks)
    if not m:
        return
    rng = random.Random(20261207)
    draws = [
        [rng.gauss(b["score"], max(b["postSd60"], 1e-6)) for _ in range(TOP_DRAWS)]
        for b in blocks
    ]
    counts = [0] * m
    for d in range(TOP_DRAWS):
        top = heapq.nlargest(min(TOP_N, m), range(m), key=lambda i: draws[i][d])
        for i in top:
            counts[i] += 1
    for i, block in enumerate(blocks):
        block["top5"] = round(counts[i] / TOP_DRAWS, 4)


def compute_ranks(records, month_cutoff):
    """
    Empirical-Bayes season and last-30-days rankings.

    The season board still needs 35% of his team's games as starts; the 30-day
    board still needs 6 starts in the window. For each board the league prior is
    fit only on the goalies who qualify, then every qualifying reading is
    shrunk toward that prior by its own uncertainty.
    """
    priors = {}
    for board in ("season", "month"):
        entries = []
        for rec in records:
            cutoff = month_cutoff if board == "month" else None
            starts = _starts(rec["games"], cutoff)
            minimum = RANK_MONTH_MIN_STARTS if board == "month" else rec["season_min"]
            if len(starts) < minimum:
                continue
            summary = _start_summary(starts)
            if summary:
                entries.append((rec, summary))
        if not entries:
            priors[board] = None
            continue

        mu, tau2, pooled_var, sigma2 = _fit_prior([s for _, s in entries])
        blocks = []
        for (rec, summary), var in zip(entries, sigma2):
            block = _rank_block(summary, mu, tau2, var)
            rec["ranks"][board] = block
            blocks.append(block)
        _assign_top5(blocks)
        priors[board] = {
            "meanPerGame": round(mu, 4),
            "betweenSdPerGame": round(math.sqrt(tau2), 4),
            "pooledSdPerGame": round(math.sqrt(pooled_var), 4),
            "goalies": len(entries),
        }

    for rec in records:
        season, month = rec["ranks"].get("season"), rec["ranks"].get("month")
        rec["index"]["rank"] = {"season": season, "month": month} if (season or month) else None
    return priors


def main():
    if not os.path.exists(DB_PATH):
        print("No database yet -- run collect.py first.")
        return

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row

    # The rolling window ends on the most recent game in the data, so the
    # board does not drift just because nobody rebuilt on a given day.
    latest_date = conn.execute(
        "SELECT MAX(game_date) FROM goalie_games").fetchone()[0]
    month_cutoff = (
        date.fromisoformat(latest_date) - timedelta(days=RANK_MONTH_DAYS - 1)
    ).isoformat()

    # Games played by each club, for the rising season minimum.
    team_gp = {}
    for home, away in conn.execute("SELECT home_abbrev, away_abbrev FROM games"):
        for club in (home, away):
            if club:
                team_gp[club] = team_gp.get(club, 0) + 1
    league_gp = max(team_gp.values()) if team_gp else 0

    print("Training expected-goals model...")
    xg_model = xg.train_from_db(conn)
    print("  done")

    ended_by_game = {
        r["game_id"]: (r["ended_in"] or "REG")
        for r in conn.execute("SELECT game_id, ended_in FROM games")
    }

    goalie_ids = [r[0] for r in conn.execute(
        "SELECT DISTINCT goalie_id FROM goalie_games ORDER BY goalie_id"
    )]
    print(f"Exporting {len(goalie_ids)} goalies...")

    index = []
    records = []
    total_files = 0

    for gid in goalie_ids:
        appearances = conn.execute(
            "SELECT * FROM goalie_games WHERE goalie_id = ? ORDER BY game_date",
            (gid,),
        ).fetchall()
        if not appearances:
            continue

        # Full name / headshot from the player landing page (cached).
        try:
            landing = player_landing(gid)
            first = (landing.get("firstName") or {}).get("default", "")
            last = (landing.get("lastName") or {}).get("default", "")
            name = f"{first} {last}".strip() or f"Goalie {gid}"
            headshot = landing.get("headshot")
            number = landing.get("sweaterNumber")
        except Exception:
            name, headshot, number = f"Goalie {gid}", None, None

        # Most recent team is the one to display.
        team = appearances[-1]["team_abbrev"]

        seasons = {}
        last_games, last_shots = [], []
        for season_key, label in SEASON_LABELS.items():
            games = []
            for r in appearances:
                if r["season"] != season_key:
                    continue
                games.append({
                    "gameId": r["game_id"],
                    "date": r["game_date"],
                    "opp": r["opponent_abbrev"],
                    "home": bool(r["is_home"]),
                    "started": bool(r["started"]),
                    "pulled": bool(r["pulled"]),
                    "decision": r["decision"],
                    "toi": r["toi_minutes"],
                    "sa": r["shots_against"],
                    "ga": r["goals_against"],
                    "saves": r["saves"],
                    "sv": r["save_pctg"],
                    "endedIn": ended_by_game.get(r["game_id"]) or "REG",
                })

            if not games:
                continue

            shots = []
            for r in conn.execute(
                """SELECT * FROM shots
                   WHERE goalie_id = ? AND season = ?
                   ORDER BY game_date, period, seconds_in_period""",
                (gid, season_key),
            ):
                if r["is_goal"]:
                    result = "goal"
                elif r["event_type"] == "shot-on-goal":
                    result = "save"
                else:
                    result = "miss"

                shot = {
                    "date": r["game_date"],
                    "period": r["period"],
                    "time": r["time_in_period"],
                    "opp": r["team_abbrev"],
                    "x": r["x_norm"],
                    "y": r["y_norm"],
                    "type": r["shot_type"],
                    "result": result,
                    "strength": r["strength"],
                    "sit": r["situation"] or "other",
                    "distance": r["distance"],
                    "shooter": r["shooter_name"],
                    "rebound": bool(r["is_rebound"]),
                }

                # Expected goals only makes sense for shots that could score.
                if result != "miss":
                    raw = xg.raw_features(
                        r["distance"], r["angle"], r["shot_type"],
                        r["strength"], r["is_rebound"],
                    )
                    shot["xg"] = round(xg.predict(xg_model, raw), 4)

                shots.append(shot)

            # Sum expected goals by date, then attach it to each game. A goalie
            # cannot play twice on one date, so the date is a safe key.
            xga_by_date = {}
            for s in shots:
                if s["result"] != "miss":
                    xga_by_date[s["date"]] = xga_by_date.get(s["date"], 0.0) + s["xg"]
            for g in games:
                g["xga"] = round(xga_by_date.get(g["date"], 0.0), 2)

            # Shootout attempts are stored separately. A shootout save % is
            # saves / (saves + shootout goals); missed attempts are excluded.
            so_by_game = {}
            for r in conn.execute(
                "SELECT game_id, is_goal FROM shootout_shots "
                "WHERE goalie_id = ? AND season = ?",
                (gid, season_key),
            ):
                d = so_by_game.setdefault(r["game_id"], {"att": 0, "saves": 0, "ga": 0})
                d["att"] += 1
                if r["is_goal"]:
                    d["ga"] += 1
                else:
                    d["saves"] += 1
            for g in games:
                d = so_by_game.get(g["gameId"])
                if d:
                    g["so"] = {
                        "att": d["att"],
                        "saves": d["saves"],
                        "ga": d["ga"],
                        "sv": round(d["saves"] / d["att"], 4) if d["att"] else None,
                    }
                elif (ended_by_game.get(g["gameId"]) == "SO"
                      and g.get("decision") in ("W", "O")):
                    # He was in the shootout but never faced a shot on goal
                    # (the opponent missed every attempt). Keep him in the
                    # shootout record; his save % is simply undefined.
                    g["so"] = {"att": 0, "saves": 0, "ga": 0, "sv": None}

            seasons[label] = {"games": games, "shots": shots}
            last_games, last_shots = games, shots

        if not seasons:
            continue

        form = compute_form(last_games, last_shots)
        cons = compute_consistency(last_games)
        season_min = max(1, math.ceil(RANK_SEASON_SHARE * team_gp.get(team, league_gp)))

        payload = {
            "id": gid,
            "name": name,
            "team": team,
            "number": number,
            "headshot": headshot,
            "seasons": seasons,
        }

        body = json.dumps(payload, ensure_ascii=True, separators=(",", ":"),
                          allow_nan=False)
        write_js(
            os.path.join(OUT_DIR, f"goalie-{gid}.js"),
            "window.GOALIE_DATA = window.GOALIE_DATA || {};\n"
            f"window.GOALIE_DATA[{gid}] = {body};\n",
        )
        total_files += 1

        games_count = sum(len(s["games"]) for s in seasons.values())
        shots_count = sum(len(s["shots"]) for s in seasons.values())
        season_xga = sum(g.get("xga") or 0 for s in seasons.values() for g in s["games"])
        season_ga = sum(g["ga"] or 0 for s in seasons.values() for g in s["games"])
        so_att = sum((g.get("so") or {}).get("att", 0)
                     for s in seasons.values() for g in s["games"])
        so_saves = sum((g.get("so") or {}).get("saves", 0)
                       for s in seasons.values() for g in s["games"])
        so_ga = sum((g.get("so") or {}).get("ga", 0)
                    for s in seasons.values() for g in s["games"])
        entry = {
            "id": gid,
            "name": name,
            "team": team,
            "number": number,
            "headshot": headshot,
            "gp": games_count,
            "shots": shots_count,
            "xga": round(season_xga, 1),
            "gsaa": round(season_xga - season_ga, 1),
            "soAtt": so_att,
            "soSaves": so_saves,
            "soGoals": so_ga,
            "soSv": round(so_saves / so_att, 4) if so_att else None,
            "form": form,
            "cons": cons,
        }
        records.append({
            "index": entry,
            "games": last_games,
            "season_min": season_min,
            "ranks": {},
        })

    rank_model = compute_ranks(records, month_cutoff)
    index = [rec["index"] for rec in records]
    index.sort(key=lambda g: (g["name"].split()[-1], g["name"]))
    if index:
        print(f"  {len(index)} goalies")

    meta = {
        "generatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "seasons": list(SEASON_LABELS.values()),
        "seasonShare": RANK_SEASON_SHARE,
        "monthWindow": {
            "start": month_cutoff,
            "end": latest_date,
            "days": RANK_MONTH_DAYS,
            "minStarts": RANK_MONTH_MIN_STARTS,
        },
        "rankModel": rank_model,
        "goalies": index,
    }
    write_js(
        os.path.join(OUT_DIR, "index.js"),
        "window.GOALIE_INDEX = "
        + json.dumps(meta, ensure_ascii=True, separators=(",", ":"),
                     allow_nan=False)
        + ";\n",
    )

    print(f"Done. Wrote data/index.js and {total_files} goalie files.")
    conn.close()


if __name__ == "__main__":
    main()
