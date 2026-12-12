"""
export.py -- write the files the website reads.

Output:
  data/index.js        -> window.GOALIE_INDEX   (manifest: who exists)
  data/goalie-<id>.js  -> window.GOALIE_DATA[id] (games + shots for one goalie)

The site loads index.js first, then pulls one goalie file at a time. That
keeps the page fast even with 100+ goalies.
"""

import html
import json
import math
import os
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

COUNTRY_NAMES = {
    "CAN": "Canada", "USA": "United States", "SWE": "Sweden", "RUS": "Russia",
    "FIN": "Finland", "CZE": "Czechia", "CHE": "Switzerland", "BLR": "Belarus",
    "DEU": "Germany", "SVK": "Slovakia", "LVA": "Latvia", "AUT": "Austria",
    "DNK": "Denmark", "NOR": "Norway", "FRA": "France", "AUS": "Australia",
    "GBR": "United Kingdom", "SVN": "Slovenia", "POL": "Poland", "HUN": "Hungary",
    "ITA": "Italy", "KAZ": "Kazakhstan", "UKR": "Ukraine", "JPN": "Japan",
    "KOR": "South Korea", "CHN": "China", "NLD": "Netherlands", "BEL": "Belgium",
    "EST": "Estonia", "LTU": "Lithuania", "CRO": "Croatia", "SRB": "Serbia",
    "ROU": "Romania", "BGR": "Bulgaria", "ESP": "Spain", "PRT": "Portugal",
    "TUR": "Türkiye", "ISR": "Israel", "MEX": "Mexico", "BRA": "Brazil",
    "ARG": "Argentina", "ZAF": "South Africa", "NZL": "New Zealand",
    "IRL": "Ireland", "ISL": "Iceland", "LUX": "Luxembourg", "GEO": "Georgia",
    "ARM": "Armenia", "AZE": "Azerbaijan", "UZB": "Uzbekistan",
}

SITE = "https://nhlgoalietracker.com"
STATS_TEMPLATE = os.path.join(ROOT, "stats_template.html")
STATS_PAGE = os.path.join(ROOT, "stats.html")
SITEMAP = os.path.join(ROOT, "sitemap.xml")


def _num(value, digits, signed=False):
    if value is None:
        return "—"
    return f"{value:+.{digits}f}" if signed else f"{value:.{digits}f}"


def _data(value, digits=4):
    if value is None:
        return ""
    return f"{value:.{digits}f}"


def _localized(value):
    """NHL name fields are sometimes plain strings, sometimes {default: ...}."""
    if isinstance(value, dict):
        return value.get("default") or ""
    return value or ""


def _country_name(code):
    return COUNTRY_NAMES.get(code or "", code or "")


def write_stats_page(rows):
    """Static, crawlable stats page. Generated on every export."""
    now = datetime.now(timezone.utc)
    generated = f"Data updated {now:%b} {now.day}, {now.year}, {now:%H:%M} UTC"
    labels = list(SEASON_LABELS.values())
    latest = labels[-1]
    season_order = {label: i for i, label in enumerate(labels)}
    ordered = sorted(rows, key=lambda r: (
        -season_order.get(r["season"], 0),
        -r["gp"],
        r["name"],
    ))

    options = []
    for label in reversed(labels):
        selected = " selected" if label == latest else ""
        options.append(
            f'<option value="{html.escape(label)}"{selected}>{html.escape(label)}</option>'
        )

    body = []
    for r in ordered:
        body.append(
            f'<tr data-season="{html.escape(r["season"])}" '
            f'data-gp="{r["gp"]}" data-gs="{r["gs"]}" '
            f'data-w="{r["w"]}" data-l="{r["l"]}" data-otl="{r["otl"]}" '
            f'data-gaa="{_data(r["gaa"])}" data-sv="{_data(r["sv"])}" '
            f'data-ga="{r["ga"]}" data-sa="{r["sa"]}">'
            f'<td><a href="goalies.html?goalie={r["id"]}">{html.escape(r["name"])}</a></td>'
            f'<td>{html.escape(r["team"] or "—")}</td>'
            f'<td>{r["gp"]}</td><td>{r["gs"]}</td>'
            f'<td>{r["w"]}</td><td>{r["l"]}</td><td>{r["otl"]}</td>'
            f'<td>{_num(r["gaa"], 2)}</td><td>{_num(r["sv"], 3)}</td>'
            f'<td>{r["ga"]}</td><td>{r["sa"]}</td>'
            "</tr>"
        )

    with open(STATS_TEMPLATE, encoding="utf-8") as fh:
        page = fh.read()
    page = page.replace("{{GENERATED}}", generated)
    page = page.replace("{{SEASON_OPTIONS}}", "\n".join(options))
    page = page.replace("<!-- STATS_ROWS -->", "\n".join(body))
    with open(STATS_PAGE, "w", encoding="utf-8") as fh:
        fh.write(page)


def write_sitemap():
    """Refresh lastmod daily and include every indexable page."""
    today = datetime.now(timezone.utc).date().isoformat()
    pages = [
        ("/", "1.0", "daily"),
        ("/stats.html", "0.9", "daily"),
        ("/board.html", "0.9", "daily"),
        ("/goalies.html", "0.9", "daily"),
        ("/about.html", "0.5", "monthly"),
    ]
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for path, priority, freq in pages:
        lines.append("  <url>")
        lines.append(f"    <loc>{SITE}{path}</loc>")
        lines.append(f"    <lastmod>{today}</lastmod>")
        lines.append(f"    <changefreq>{freq}</changefreq>")
        lines.append(f"    <priority>{priority}</priority>")
        lines.append("  </url>")
    lines.append("</urlset>")
    with open(SITEMAP, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def write_js(path, content):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)


FORM_WINDOW = 4      # games in the "recent" window
FORM_MIN_PRIOR = 3   # need at least this many earlier games for a baseline
CONS_MIN_STARTS = 5  # starts needed before a consistency reading is shown
RANK_MONTH_DAYS = 30         # rolling window for the recent power ranking
RANK_MONTH_MIN_STARTS = 6    # starts needed inside that window to qualify
RANK_SEASON_SHARE = 0.35     # share of his team's games needed as starts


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


def _rank_block(starts, min_starts):
    """
    One power-ranking reading from a set of starts.

    Score = GSAA/60 minus one standard error. The error bar uses the
    game-to-game spread of GSAA and shrinks as starts pile up, so a wild
    goalie and a small sample both give back some of their raw rate --
    without any hand-picked weights. Returns None with too few starts.
    """
    n = len(starts)
    if n < min_starts:
        return None

    vals = [(g.get("xga") or 0.0) - (g.get("ga") or 0) for g in starts]
    toi = sum(g.get("toi") or 0 for g in starts)
    if not toi:
        return None

    mean = sum(vals) / n
    sd = (sum((v - mean) ** 2 for v in vals) / n) ** 0.5
    mean_toi = toi / n
    se60 = (sd / (n ** 0.5)) * 60.0 / mean_toi

    gsaa = sum(vals)
    gsaa60 = gsaa * 60.0 / toi
    sa = sum(g.get("sa") or 0 for g in starts)
    saves = sum(g.get("saves") or 0 for g in starts)

    return {
        "n": n,
        "toi": round(toi, 1),
        "gsaa": round(gsaa, 1),
        "gsaa60": round(gsaa60, 3),
        "sd": round(sd, 2),
        "se60": round(se60, 3),
        "score": round(gsaa60 - se60, 3),
        "qs": round(sum(1 for v in vals if v > 0) / n, 4),
        "sv": round(saves / sa, 4) if sa else None,
        "sa": int(sa),
    }


def compute_rank(games, month_cutoff, season_min):
    """
    Season and last-30-days power readings.

    The season list needs RANK_SEASON_SHARE of his team's games as starts, so
    the bar rises by itself as the schedule fills in. The 30-day list stands on
    its own: 6 starts inside the window, even for a goalie who has not played
    enough of the season to make the season board.
    """
    starts = [
        g for g in games
        if g.get("started") and g.get("xga") is not None and (g.get("toi") or 0) >= 20
    ]
    month_starts = [g for g in starts if (g.get("date") or "") >= month_cutoff]
    season = _rank_block(starts, season_min)
    month = _rank_block(month_starts, RANK_MONTH_MIN_STARTS)
    if season is None and month is None:
        return None
    return {"season": season, "month": month}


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
    stats_rows = []
    total_files = 0

    for gid in goalie_ids:
        appearances = conn.execute(
            "SELECT * FROM goalie_games WHERE goalie_id = ? ORDER BY game_date",
            (gid,),
        ).fetchall()
        if not appearances:
            continue

        # Full name / headshot / personal details from the player landing page.
        try:
            landing = player_landing(gid)
            first = (landing.get("firstName") or {}).get("default", "")
            last = (landing.get("lastName") or {}).get("default", "")
            name = f"{first} {last}".strip() or f"Goalie {gid}"
            headshot = landing.get("headshot")
            number = landing.get("sweaterNumber")
            draft = landing.get("draftDetails") or {}
            personal = {
                "birthDate": landing.get("birthDate"),
                "birthCity": _localized(landing.get("birthCity")),
                "birthState": _localized(landing.get("birthStateProvince")),
                "birthCountry": _country_name(landing.get("birthCountry")),
                "heightIn": landing.get("heightInInches"),
                "heightCm": landing.get("heightInCentimeters"),
                "weightLb": landing.get("weightInPounds"),
                "weightKg": landing.get("weightInKilograms"),
                "catches": landing.get("shootsCatches"),
                "draftYear": draft.get("year"),
                "draftTeam": draft.get("teamAbbrev"),
                "draftRound": draft.get("round"),
                "draftOverall": draft.get("overallPick"),
            }
        except Exception:
            name, headshot, number = f"Goalie {gid}", None, None
            personal = None

        # Most recent team is the one to display.
        team = appearances[-1]["team_abbrev"]

        seasons = {}
        season_teams = {}
        last_games, last_shots = [], []
        for season_key, label in SEASON_LABELS.items():
            games = []
            for r in appearances:
                if r["season"] != season_key:
                    continue
                season_teams[label] = r["team_abbrev"]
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
        rank = compute_rank(last_games, month_cutoff, season_min)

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
        # One stats row per season so the season picker can switch between
        # them. With a single season this is the same table it has always been.
        for label, season_data in seasons.items():
            sgames = season_data["games"]
            s_gs = sum(1 for g in sgames if g.get("started"))
            s_w = sum(1 for g in sgames if g.get("decision") == "W")
            s_l = sum(1 for g in sgames if g.get("decision") == "L")
            s_otl = sum(1 for g in sgames if g.get("decision") == "O")
            s_sa = sum(g.get("sa") or 0 for g in sgames)
            s_ga = sum(g.get("ga") or 0 for g in sgames)
            s_saves = sum(g.get("saves") or 0 for g in sgames)
            s_toi = sum(g.get("toi") or 0 for g in sgames)
            stats_rows.append({
                "id": gid,
                "name": name,
                "team": season_teams.get(label) or team,
                "season": label,
                "gp": len(sgames),
                "gs": s_gs,
                "w": s_w,
                "l": s_l,
                "otl": s_otl,
                "sv": (s_saves / s_sa) if s_sa else None,
                "gaa": (s_ga * 60.0 / s_toi) if s_toi else None,
                "sa": s_sa,
                "ga": s_ga,
            })
        index.append({
            "id": gid,
            "name": name,
            "team": team,
            "number": number,
            "headshot": headshot,
            "personal": personal,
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
            "rank": rank,
        })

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
        "goalies": index,
    }
    write_js(
        os.path.join(OUT_DIR, "index.js"),
        "window.GOALIE_INDEX = "
        + json.dumps(meta, ensure_ascii=True, separators=(",", ":"),
                     allow_nan=False)
        + ";\n",
    )

    write_stats_page(stats_rows)
    write_sitemap()

    print(f"Done. Wrote data/index.js, stats.html, sitemap.xml and {total_files} goalie files.")
    conn.close()


if __name__ == "__main__":
    main()
