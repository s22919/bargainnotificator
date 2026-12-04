"""Category queue: priority categories more often, others by number of new offers, none waits too long."""
import unittest
from collections import Counter

from categories import canonical
from main import Queue

CATEGORIES = ["pcs", "gpu", "cpu", "ram", "motherboard", "drives", "psu", "case", "cooling"]
PRIORITY = ["pcs", "gpu", "cpu", "ram"]


def run(queue: Queue, steps: int, fresh: dict[str, int] | None = None, max_gap: float = 900) -> list[str]:
    picks = []
    for step in range(steps):
        now = 1000.0 + step * 30
        category = queue.next(CATEGORIES, PRIORITY, 3, max_gap, now)
        queue.done(category, (fresh or {}).get(category, 0), now)
        picks.append(category)
    return picks


class CategoryQueue(unittest.TestCase):
    def test_priority_three_times_more_often(self):
        picks = run(Queue(), 17 * 20)
        counts = Counter(picks)
        self.assertEqual(picks[0], "pcs")
        for category in PRIORITY:
            self.assertAlmostEqual(counts[category], 60, delta=2)
        self.assertAlmostEqual(sum(counts[c] for c in CATEGORIES if c not in PRIORITY), 100, delta=2)

    def test_busy_others_more_often_quiet_less(self):
        counts = Counter(run(Queue(), 17 * 30, fresh={"drives": 5, "case": 0}))
        self.assertGreater(counts["drives"], counts["case"])

    def test_quiet_category_waits_no_longer_than_limit(self):
        picks = run(Queue(), 17 * 30, fresh={"drives": 20, "psu": 20, "motherboard": 20}, max_gap=900)
        steps = [i for i, c in enumerate(picks) if c == "case"]
        gaps = [b - a for a, b in zip(steps, steps[1:])]
        # 900 s = 30 steps of 30 s; the next "others" slot comes up every few steps
        self.assertLessEqual(max(gaps), 30 + 4)

    def test_old_polish_category_names_still_work(self):
        self.assertEqual([canonical(c) for c in ["komputery", "procesor", "Dyski ", "gpu"]], ["pcs", "cpu", "drives", "gpu"])


if __name__ == "__main__":
    unittest.main()
