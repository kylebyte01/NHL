"""
Tims Hockey Challenge picks
===========================

The top three players in each group by anytime-goalscorer odds, with season
stats from the NHL.

Needs ODDS_API_KEY in the environment (https://the-odds-api.com).
The day's result is cached in tims_picks.json, so odds credits are spent once.
"""
from __future__ import annotations

import json
import os
import statistics
import threading
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Callable
from zoneinfo import ZoneInfo

import requests

PICKS_URL = "https://api.hockeychallengehelper.com/api/picks"   # unofficial
ODDS_URL = "https://api.the-odds-api.com/v4/sports/icehockey_nhl/events"
NHL_URL = "https://api-web.nhle.com/v1"
TOP_N = 3
CACHE_PATH = os.getenv("TIMS_CACHE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "tims_picks.json"))
EASTERN = ZoneInfo("America/New_York")
CHECK_HOURS = range(11, 19)     # automatic checks, 11 AM - 6 PM Eastern
CHECK_EVERY = 3600              # seconds
COOLDOWN = 900                  # seconds between forced refreshes (saves API credits)
RETRY_INCOMPLETE = 3 * 3600     # retry a group that had no odds

_lock = threading.Lock()
_message = "No picks yet today."


class NotReady(Exception):
    """Picks can't be made right now. The message is safe to show."""


def _today() -> str:
    return datetime.now(EASTERN).date().isoformat()


def _norm(name: str) -> str:
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return "".join(c for c in plain.lower() if c.isalnum())


def _get_groups() -> list[list[dict]]:
    r = requests.get(PICKS_URL, timeout=20, headers={
        "User-Agent": "Mozilla/5.0",
        "Origin": "https://hockeychallengehelper.com",
        "Referer": "https://hockeychallengehelper.com/",
    })
    if r.status_code == 404 and r.text.strip() == "NoPicks":
        raise NotReady("No picks posted yet.")
    if not r.ok:
        raise NotReady(f"Player list unavailable (HTTP {r.status_code}).")
    data = r.json()
    if not str(data.get("dateTimeAvailable", "")).startswith(_today()):
        raise NotReady("Today's player list isn't posted yet.")
    return [group["players"] for group in data["playerLists"]]


def _odds_json(url: str, **params):
    r = requests.get(url, params=params, timeout=20)
    if not r.ok:    # never include the URL: it contains the API key
        raise NotReady(f"Odds API error (HTTP {r.status_code}).")
    return r.json()


def _get_odds(key: str) -> dict[str, float]:
    """Median implied goal probability per player, for upcoming games."""
    now = datetime.now(timezone.utc)
    probs: dict[str, list[float]] = {}
    for event in _odds_json(ODDS_URL, apiKey=key):
        start = datetime.fromisoformat(event["commence_time"].replace("Z", "+00:00"))
        if not now < start < now + timedelta(hours=18):
            continue
        odds = _odds_json(f"{ODDS_URL}/{event['id']}/odds", apiKey=key, regions="us",
                          oddsFormat="decimal", markets="player_goal_scorer_anytime")
        for book in odds.get("bookmakers", []):
            for market in book["markets"]:
                for o in market["outcomes"]:
                    if o["name"] == "Yes":
                        probs.setdefault(_norm(o["description"]), []).append(1 / o["price"])
    return {name: statistics.median(v) for name, v in probs.items()}


def _get_stats() -> tuple[dict[str, dict], set[str]]:
    """Season stats for skaters playing today, and the teams whose games have started.

    Stats are a bonus: if the NHL API fails, picks are still shown without them.
    """
    stats: dict[str, dict] = {}
    started: set[str] = set()
    teams: set[str] = set()
    try:
        week = requests.get(f"{NHL_URL}/schedule/{_today()}", timeout=20).json()["gameWeek"]
        for day in week:
            if day["date"] != _today():
                continue
            for game in day["games"]:
                pair = {game["awayTeam"]["abbrev"], game["homeTeam"]["abbrev"]}
                teams |= pair
                if game["gameState"] not in ("FUT", "PRE"):
                    started |= pair
    except (requests.RequestException, ValueError, KeyError):
        return stats, started
    for team in teams:
        try:
            club = requests.get(f"{NHL_URL}/club-stats/{team}/now", timeout=20).json()
            for s in club["skaters"]:
                name = f"{s['firstName']['default']} {s['lastName']['default']}"
                stats[_norm(name)] = {
                    "team": team, "gp": s["gamesPlayed"], "g": s["goals"],
                    "a": s["assists"], "p": s["points"], "sog": s["shots"],
                }
        except (requests.RequestException, ValueError, KeyError):
            continue
    return stats, started


def _rank(groups: list[list[dict]], odds: dict[str, float], stats: dict[str, dict],
          old: list[list[dict]], started: set[str]) -> list[list[dict]]:
    ranked = []
    for i, players in enumerate(groups):
        best: dict[str, dict] = {}
        # started games have no odds any more, so keep those earlier entries
        for p in old[i] if i < len(old) else []:
            if p["team"] in started:
                best[p["name"]] = p
        for p in players:
            name, key = p["fullName"], _norm(p["fullName"])
            if key in odds:
                best[name] = {"name": name, "team": p.get("team") or "",
                              "chance": round(odds[key] * 100), **stats.get(key, {})}
        ranked.append(sorted(best.values(), key=lambda p: p["chance"], reverse=True)[:TOP_N])
    if not any(ranked):
        raise NotReady("No goalscorer odds available yet.")
    return ranked


def _cached() -> dict | None:
    try:
        with open(CACHE_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data if data.get("date") == _today() and "groups" in data else None
    except (OSError, ValueError, AttributeError):
        return None


def current() -> dict:
    """What the web page shows. Never calls an external API."""
    return _cached() or {"date": _today(), "groups": [], "message": _message}


def update(log: Callable[[str], None], force: bool = False) -> dict:
    """Fetch today's picks. Saved picks are kept unless forced or incomplete."""
    global _message
    with _lock:
        old = _cached()
        if old:
            age = time.time() - old.get("fetched", 0)
            wait = COOLDOWN if force else RETRY_INCOMPLETE
            if age < wait or (not force and all(old["groups"])):
                return old
        try:
            key = os.getenv("ODDS_API_KEY", "").strip()
            if not key:
                raise NotReady("ODDS_API_KEY is not set on the server.")
            groups = _get_groups()      # first, so no credits are used without a list
            odds = _get_odds(key)
            stats, started = _get_stats()
            ranked = _rank(groups, odds, stats, old["groups"] if old else [], started)
            data = {"date": _today(), "groups": ranked, "message": "", "fetched": time.time()}
            with open(CACHE_PATH, "w", encoding="utf-8") as f:
                json.dump(data, f)
            log("Tims picks updated.")
        except NotReady as exc:
            _message = str(exc)
            log(f"Tims picks: {_message}")
        except Exception as exc:        # type only, so the API key can't leak
            _message = "Could not fetch picks."
            log(f"ERROR: Tims picks failed ({type(exc).__name__}).")
    return current()


def run_scheduler(log: Callable[[str], None]) -> None:
    while True:
        if datetime.now(EASTERN).hour in CHECK_HOURS:
            update(log)
        time.sleep(CHECK_EVERY)
