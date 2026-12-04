"""
nhl.py -- tiny helpers for talking to the NHL's public API.

Every response is cached on disk so re-runs are instant and we don't
hammer the NHL's servers. The cache lives OUTSIDE OneDrive (in
%LOCALAPPDATA%) because play-by-play files are large.
"""

import json
import os
import time
import urllib.request
import urllib.error

API = "https://api-web.nhle.com/v1"
UA = "Mozilla/5.0 (personal goalie-stats project)"

# Cache goes to %LOCALAPPDATA%\goalie-tracker-cache so OneDrive doesn't
# try to sync hundreds of megabytes of raw JSON.
CACHE_DIR = os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
    "goalie-tracker-cache",
)


def _fetch(url, tries=3):
    last_error = None
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # network hiccup, rate limit, etc.
            last_error = exc
            time.sleep(1.5 * (attempt + 1))
    raise last_error


def cached_json(cache_name, url, max_age_seconds=None):
    """
    Return parsed JSON, using the on-disk cache when available.

    max_age_seconds: if set, a cached file older than this is refetched.
    Schedules use it so newly played games show up; game data does not,
    because a finished game never changes.
    """
    os.makedirs(CACHE_DIR, exist_ok=True)
    path = os.path.join(CACHE_DIR, cache_name)
    if os.path.exists(path):
        fresh = True
        if max_age_seconds is not None:
            fresh = (time.time() - os.path.getmtime(path)) < max_age_seconds
        if fresh:
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    return json.load(fh)
            except (json.JSONDecodeError, OSError):
                os.remove(path)  # corrupt cache entry -- refetch

    data = _fetch(url)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    return data


def player_landing(player_id):
    return cached_json(
        f"player-{player_id}.json",
        f"{API}/player/{player_id}/landing",
    )


def game_log(player_id, season, game_type=2):
    return cached_json(
        f"gamelog-{player_id}-{season}-{game_type}.json",
        f"{API}/player/{player_id}/game-log/{season}/{game_type}",
    )


def play_by_play(game_id):
    return cached_json(
        f"pbp-{game_id}.json",
        f"{API}/gamecenter/{game_id}/play-by-play",
    )
