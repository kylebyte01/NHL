"""Score changes and TV delays, with no real game or bulb.

Run:  python -m unittest discover tests
"""
import asyncio
import os
import sys
import unittest
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import main  # noqa: E402


class FakeNhl:
    def __init__(self, scores):
        self.scores = list(scores)

    async def fetch_game_status(self, game_id):
        await asyncio.sleep(0)
        away, home = self.scores.pop(0)
        state = "LIVE" if self.scores else "FINAL"
        return main.GameStatus("TOR", "MTL", state, away, home)


def flashes(scores, delay=0.2):
    async def go():
        config = main.AppConfig(primary_delay_seconds=delay, default_delay_seconds=delay,
                                poll_live_seconds=0.01)
        game = main.GameInfo(1, "TOR", "MTL", "Toronto", "Montreal",
                             datetime.now(timezone.utc), "LIVE")
        queue = asyncio.Queue()
        await main.monitor_game(game, FakeNhl(scores), queue, asyncio.Event(), config)
        return [queue.get_nowait().scoring_team for _ in range(queue.qsize())]
    return asyncio.run(go())


class GoalTests(unittest.TestCase):
    def test_goal_flashes_once(self):
        self.assertEqual(flashes([(0, 0), (1, 0), (1, 0)]), ["TOR"])

    def test_disallowed_goal_does_not_flash(self):
        self.assertEqual(flashes([(0, 0), (1, 0), (0, 0)]), [])

    def test_reawarded_goal_flashes_once(self):
        self.assertEqual(flashes([(0, 0), (0, 1), (0, 0), (0, 1)]), ["MTL"])

    def test_explicit_game_delay_wins(self):
        config = main.AppConfig(game_delays={1: 5.0})
        game = main.GameInfo(1, "TOR", "MTL", "", "", datetime.now(timezone.utc), "LIVE")
        self.assertEqual(config.delay_for(game), 5.0)


if __name__ == "__main__":
    unittest.main()
