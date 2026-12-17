"""Offline replay of docs/game-mode-research.md. No device or app imports."""
import unittest


def switches(capacity, guarded=True):
    """Sample the space left by other programs, in MiB, every five seconds."""
    events = []
    loaded = True
    since = released = None
    for t in range(0, 601, 5):
        space = capacity(t)
        if space is None:
            since = None
            continue
        free = space - (4397 if loaded else 0)
        if not guarded:
            change = free <= 1024 if loaded else free > 2048
        else:
            eligible = free <= 1024 if loaded else free - 4397 >= 2048
            if not eligible:
                since = None
                continue
            if since is None:
                since = t
            change = (t - since >= 10 if loaded else
                      t - released >= 300 and t - since >= 120)
        if change:
            if loaded:
                released = t
            loaded = not loaded
            since = None
            events.append(t)
    return events


class VramSimulation(unittest.TestCase):
    def test_research_table(self):
        cases = [
            (lambda t: 5100, 121, [10]),
            (lambda t: 5100 if t == 15 else 8000, 2, []),
            (lambda t: 5100 if t < 240 else 8000, 48, [10, 360]),
            (lambda t: 5100 if t < 240 else (6400 if t % 10 else 6500), 48, [10]),
            (lambda t: 5100 if t < 240 else (8000 if t % 100 else None), 48, [10]),
        ]
        for i, (capacity, count, expected) in enumerate(cases):
            with self.subTest(row=i + 1):
                self.assertEqual(len(switches(capacity, guarded=False)), count)
                self.assertEqual(switches(capacity), expected)

    def test_thresholds_and_overlapping_waits(self):
        self.assertEqual(switches(lambda t: 4397 + 1025), [])
        self.assertEqual(switches(lambda t: 4397 + 1024 if t < 15 else 6444), [10])
        self.assertEqual(switches(lambda t: 4397 + 1024 if t < 15 else 6445), [10, 310])

    def test_missing_sample_breaks_both_streaks(self):
        def capacity(t):
            if t in (5, 300):
                return None
            return 5100 if t < 240 else 8000

        self.assertEqual(switches(capacity), [20, 425])


if __name__ == "__main__":
    unittest.main()
