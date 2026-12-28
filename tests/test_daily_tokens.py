"""Synthetic, deterministic checks for quota-point conversion."""
import sys
import unittest
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] /  'app' ))
from daily_tokens import estimate


T = 1_800_000_000
DAY = 86400


def sample(n=4, start=T, value=(50, 100, 30), plan="p", minutes=10080):
    # One disjoint five-minute block uses 3 points and 5*180 tokens.
    points = [[start + i * 60, 3 * (i // 5)] for i in range(5 * n + 1)]
    rows = [[t, "a", "high", 0, False, *value] for t, _ in points[1:]]
    return (dict(plan=plan, minutes=minutes, reset=start + minutes * 60,
                 points=points), rows)


class RateTests(unittest.TestCase):
    def estimate(self, w, rows, history=(), latest=None):
        return estimate(w, history, rows, w["points"][-1][0], latest)

    def test_account_point_and_nonoverlap(self):
        w, a = sample()
        # Token deltas on or before a segment's starting sample are excluded.
        a.insert(0, [T, "a", "high", 0, False, 10**9, 0, 0])
        result = self.estimate(w, a)
        self.assertAlmostEqual(result["rate"], 300)
        self.assertEqual((result["n"], result["delta"]), (4, 12))
        self.assertEqual(result["confidence"], "一般")

    def test_unidentified_and_child_tokens_count_once(self):
        w, a = sample()
        for i, row in enumerate(a):
            if i % 3 == 0:
                row[1:3] = ["", ""]
            if i % 2 == 0:
                row[4] = True
        self.assertAlmostEqual(self.estimate(w, a)["rate"], 300)
        for row in a:
            row[1:3] = ["", ""]
        result = self.estimate(w, a)
        self.assertAlmostEqual(result["rate"], 300)
        self.assertEqual(result["confidence"], "偏低")

    def test_cold_start(self):
        w, a = sample(1)
        self.assertIsNone(self.estimate(w, a))
        self.assertIsNone(self.estimate(w, []))
        w, a = sample()
        self.assertIsNone(self.estimate(w, [r for r in a if r[0] > T + 900]))
        self.assertIsNone(self.estimate(w, [r[:5]+[0, 0, 0] for r in a]))

    def test_future_rows_and_metadata_cannot_change_results(self):
        w, a = sample()
        before = deepcopy((w, a))
        at = T + 600
        frozen = estimate(dict(w, points=w["points"][:11]), [], a[:10], at)
        future = dict(model="other", effort="low", at=at + 1)
        extra = dict(w, reset=w["reset"] - 100,
                     points=[[at + 1, 20], [at + 2, 80]])
        self.assertEqual(estimate(w, [extra], a, at, future), frozen)
        self.assertEqual(estimate(w, [], a[::-1], at, dict(model="other")), frozen)
        self.assertEqual((w, a), before)

    def test_no_cross_plan_duration_or_later_period(self):
        older, a = sample()
        w, _ = sample(0, start=T + DAY)
        for p in (dict(older, plan="other"), dict(older, minutes=300),
                  dict(older, reset=w["reset"] - 10), dict(older, reset=w["reset"] + 30)):
            self.assertIsNone(self.estimate(w, a, [p]))
        self.assertIsNone(self.estimate(dict(w, plan=""), a, [older]))
        empty = dict(w, points=[])
        result = estimate(empty, [older], a, T + DAY)
        self.assertAlmostEqual(result["rate"], 300)
        self.assertEqual(result["source"], "历史同模型")

    def test_late_old_replies_do_not_duplicate_evidence(self):
        older, a = sample(5)
        w, _ = sample(2, start=T + 15 * 60)
        result = self.estimate(w, a, [older, older])
        self.assertEqual((result["n"], result["delta"]), (4, 12))
        self.assertEqual(result["source"], "本期与历史同模型")

    def test_ignore_quota_jump_over_idle_gap(self):
        w, a = sample(2)
        later, more = sample(2, start=T + DAY)
        w["points"] += [[t, 50 + v] for t, v in later["points"]]
        result = self.estimate(w, a + more)
        self.assertEqual((result["n"], result["delta"]), (4, 12))
        self.assertAlmostEqual(result["rate"], 300)

    def test_reversal_does_not_charge_twice(self):
        w, a = sample(3)
        # Spend 6, regress to 0 and recover to 6. Only 6 are chargeable.
        for p in w["points"][11:]:
            p[1] = 0
        w["points"][-1][1] = 6
        result = self.estimate(w, a)
        self.assertEqual((result["n"], result["delta"]), (2, 6))

    def test_robust_to_unrelated_token_spike(self):
        w, a = sample()
        a[1][6] += 2**40
        result = self.estimate(w, a)
        self.assertAlmostEqual(result["rate"], 300)
        self.assertEqual(result["n"], 3)

    def test_model_partition(self):
        w, a = sample()
        for r in a[10:]:
            r[1], r[6] = "b", 280
        target = dict(at=w["points"][-1][0], effort="high", model="a")
        self.assertAlmostEqual(self.estimate(w, a, latest=target)["rate"], 300)
        self.assertAlmostEqual(self.estimate(w, a)["rate"], 600)

    def test_effort_and_composition_weight_similar_usage(self):
        w, a = sample()
        for r in a[10:]:
            r[2], r[5:8] = "low", [300, 20, 40]
        target = dict(at=w["points"][-1][0], effort="high", model="a")
        x = self.estimate(w, a, latest=target)["rate"]
        y = self.estimate(w, a)["rate"]
        self.assertLess(x, y)
        self.assertTrue(300 <= x <= y <= 600)
        for r in a[10:]:
            r[5:8] = [100, 200, 60]
        mixed = self.estimate(w, a, latest=target)["rate"]
        self.assertLess(x, mixed)

    def test_newer_data_receive_more_weight(self):
        old, a = sample(2)
        new, b = sample(2, start=T + 2 * DAY, value=(100, 200, 60))
        self.assertGreater(self.estimate(new, a + b, [old])["rate"], 450)


if __name__ == "__main__":
    unittest.main()
