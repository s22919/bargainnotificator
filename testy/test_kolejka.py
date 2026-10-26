"""Kolejka kategorii: ważne częściej, pozostałe według liczby nowych ofert, żadna nie czeka za długo."""
import unittest
from collections import Counter

from main import Queue

CATEGORIES = ["komputery", "gpu", "procesor", "ram", "plytaglowna", "dyski", "zasilacze", "obudowa", "chlodzenie"]
PRIORITY = ["komputery", "gpu", "procesor", "ram"]


def run(queue: Queue, steps: int, fresh: dict[str, int] | None = None, max_gap: float = 900) -> list[str]:
    picks = []
    for step in range(steps):
        now = 1000.0 + step * 30
        category = queue.next(CATEGORIES, PRIORITY, 3, max_gap, now)
        queue.done(category, (fresh or {}).get(category, 0), now)
        picks.append(category)
    return picks


class Kolejka(unittest.TestCase):
    def test_wazne_trzy_razy_czesciej(self):
        picks = run(Queue(), 17 * 20)
        counts = Counter(picks)
        self.assertEqual(picks[0], "komputery")
        for category in PRIORITY:
            self.assertAlmostEqual(counts[category], 60, delta=2)
        self.assertAlmostEqual(sum(counts[c] for c in CATEGORIES if c not in PRIORITY), 100, delta=2)

    def test_ruchliwe_pozostale_czesciej_ciche_rzadziej(self):
        counts = Counter(run(Queue(), 17 * 30, fresh={"dyski": 5, "obudowa": 0}))
        self.assertGreater(counts["dyski"], counts["obudowa"])

    def test_cicha_kategoria_nie_czeka_dluzej_niz_limit(self):
        picks = run(Queue(), 17 * 30, fresh={"dyski": 20, "zasilacze": 20, "plytaglowna": 20}, max_gap=900)
        steps = [i for i, c in enumerate(picks) if c == "obudowa"]
        gaps = [b - a for a, b in zip(steps, steps[1:])]
        # 900 s = 30 kroków po 30 s; kolejne „pozostałe” miejsce pojawia się co kilka kroków
        self.assertLessEqual(max(gaps), 30 + 4)


if __name__ == "__main__":
    unittest.main()
