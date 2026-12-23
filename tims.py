"""
Tims Hockey Challenge picks
===========================

One pick per group, chosen by anytime-goalscorer odds.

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


def _choose(groups: list[list[dict]], odds: dict[str, float]) -> list[dict]:
    picks = []
    for players in groups:
        priced = [(odds[_norm(p["fullName"])], p) for p in players
                  if _norm(p["fullName"]) in odds]
        if priced:
            prob, p = max(priced, key=lambda item: item[0])
            picks.append({"name": p["fullName"], "team": p.get("team") or "",
                          "chance": round(prob * 100)})
        else:
            picks.append(None)
    if not any(picks):
        raise NotReady("No goalscorer odds available yet.")
    return picks


def _cached() -> dict | None:
    try:
        with open(CACHE_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data if data.get("date") == _today() else None
    except (OSError, ValueError, AttributeError):
        return None


def current() -> dict:
    """What the web page shows. Never calls an external API."""
    return _cached() or {"date": _today(), "picks": [], "message": _message}


def update(log: Callable[[str], None], force: bool = False) -> dict:
    """Fetch today's picks. Saved picks are kept unless forced or incomplete."""
    global _message
    with _lock:
        old = _cached()
        if old:
            age = time.time() - old.get("fetched", 0)
            wait = COOLDOWN if force else RETRY_INCOMPLETE
            if age < wait or (not force and all(old["picks"])):
                return old
        try:
            key = os.getenv("ODDS_API_KEY", "").strip()
            if not key:
                raise NotReady("ODDS_API_KEY is not set on the server.")
            groups = _get_groups()      # first, so no credits are used without a list
            picks = _choose(groups, _get_odds(key))
            if old:                     # started games have no odds: keep the earlier pick
                picks = [new or prev for new, prev in zip(picks, old["picks"])]
            data = {"date": _today(), "picks": picks, "message": "", "fetched": time.time()}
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
