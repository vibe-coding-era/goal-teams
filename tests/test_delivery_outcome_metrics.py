"""The examples below are arithmetic controls, never evidence of real product gains."""
from __future__ import annotations

import unittest


def sample(index, seconds=10, success=True, **extra):
    fields = dict(id=index, end=seconds, release=seconds, first=success, final=success,
                  charges=[(str(index), 1)], minutes=1, critical=False)
    return dict(fields, **extra)


class OutcomeMetrics(unittest.TestCase):
    def setUp(self):
        from tools import outcomes
        self.compare = outcomes.compare
        self.summary = outcomes.summarize

    def test_goal_denominator_and_late_cleanup(self):
        plan = {i: ("E1", 1200) for i in range(10)}
        rows = [sample(i, 480 if i < 8 else 1200, i < 8) for i in plan]
        result = self.summary(plan, rows)
        self.assertEqual(result["seconds"], 104 * 60)
        self.assertEqual(result["seconds_per_success"], 13 * 60)
        self.assertEqual(result["final_rate"], .8)
        rows[-1].update(end=1, release=1)
        rows[-2].update(end=1200, release=1240)
        self.assertEqual(self.summary(plan, rows)["seconds"], 8 * 480 + 1 + 1240)
        rows[-1].pop("release")
        self.assertIsNone(self.summary(plan, rows)["per_hour"])
        self.assertIsNone(self.summary(plan, rows[:-1])["per_hour"])
        with self.assertRaises(ValueError):
            self.summary(plan, rows + rows[:1])

    def test_failed_goal_and_duplicate_child_charges(self):
        plan = {1: ("E1", 20)}
        row = sample(1, success=False, accepted_features=2, total_features=3,
                     charges=[("main", 10), ("child", 2), ("child", 2)])
        result = self.summary(plan, [row])
        self.assertEqual(result["assigned"], 1)
        self.assertEqual(result["final_rate"], 0)
        self.assertEqual(result["fee"], 12)
        self.assertIsNone(result["fee_per_success"])
        self.assertEqual(self.compare(plan, [sample(1)], [row], "overall")["decision"], "reject")
        row["charges"].append(("child", 3))
        self.assertIsNone(self.summary(plan, [row])["fee"])
        self.assertEqual(self.summary(plan, [sample(1, 21)])["final_rate"], 0)

    def test_median_masks_recovery_cost(self):
        plan = {i: ("E%d" % (i // 2 + 1), 120) for i in range(12)}
        report = self.compare(plan, [sample(i) for i in plan],
                              [sample(i, 110 if i in (8, 9) else 10) for i in plan], "base")
        self.assertEqual(report["decision"], "hold")
        self.assertIn("seconds_per_success", report["reasons"])
        self.assertEqual(report["throughput_change"], -.625)
        self.assertEqual(report["candidate"]["other_p50"], 10)

    def test_penalty_is_not_time(self):
        plan = {i: ("E1", 600) for i in range(100)}
        left = [sample(i, 60 if i < 70 else 120 if i < 80 else 1, i < 80) for i in plan]
        right = [sample(i, 60 if i < 20 else 90 if i < 80 else 120 if i < 90 else 1, i < 90)
                 for i in plan]
        report = self.compare(plan, left, right, "speed")
        self.assertEqual(report["decision"], "reject")
        self.assertAlmostEqual(report["penalty_diagnostic"], .4185, places=4)
        self.assertAlmostEqual(report["throughput_change"], -.2193, places=4)

    def test_incremental_comparison_keeps_initial_assignments(self):
        plan = {i: ("E1", 120) for i in range(100)}
        def arm(rate, first):
            return [sample(i, 3600 / rate, first=i < first, label="precheck") for i in plan]
        a, b, d = arm(100, 60), arm(110, 90), arm(140, 70)
        self.assertEqual(self.summary(plan, arm(120, 80))["first_rate"], .80)
        whole = self.compare(plan, a, d, "overall")
        self.assertEqual(whole["decision"], "hold")  # no independent intervals
        self.assertAlmostEqual(whole["throughput_change"], .4)
        increment = self.compare(plan, b, d, "speed")
        self.assertAlmostEqual(increment["first_change"], -.2)
        self.assertEqual(increment["decision"], "reject")
        self.assertFalse(increment["approval_eligible"])

    def test_common_guards_and_missing_evidence(self):
        plan = {i: ("E1", 40) for i in range(10)}
        a = [sample(i, 20, first=i < 8) for i in plan]
        b = [sample(i) for i in plan]
        self.assertEqual(self.compare(plan, a, b, "speed")["decision"], "hold")
        lower = dict(throughput=.7, first=-.03, final=0)
        self.assertIn("first_bound", self.compare(plan, a, b, "speed", lower)["reasons"])
        lower.update(first=.01, throughput=-.2)
        self.assertIn("throughput_bound", self.compare(plan, a, b, "quality", lower)["reasons"])
        b[0]["charges"] = [("large", 11)]
        self.assertIn("fee_per_success", self.compare(plan, a, b, "overall")["reasons"])
        b[0]["charges"] = None
        self.assertIn("missing_cost", self.compare(plan, a, b, "overall")["reasons"])
        b[0]["critical"] = True
        self.assertEqual(self.compare(plan, a, b, "overall")["decision"], "stop")

    def test_degenerate_interval_and_high_baseline(self):
        plan = {i: ("E1", 120) for i in range(2)}
        left, right = [sample(i, 20) for i in plan], [sample(i) for i in plan]
        degenerate = dict(throughput=1, first=0, final=0)
        result = self.compare(plan, left, right, "speed", degenerate)
        self.assertEqual(result["decision"], "hold")
        self.assertIn("final_bound", result["reasons"])
        self.assertIn("high_baseline", self.compare(plan, left, right, "quality",
                                                    calibration=.99)["reasons"])
        right[0]["first"] = None
        self.assertIn("first_snapshot", self.compare(plan, left, right, "quality")["reasons"])

    def test_synthetic_csv_pairs_never_promote(self):
        from tools.outcomes import replay
        source = ("header\n"
                  "纯构造，非实测,Q60,A,001,E1,120,10,10,1,1\n"
                  "纯构造，非实测,Q60,B,001,E1,120,5,5,1,1\n").encode("utf-8-sig")
        result = replay(source)
        self.assertEqual(result["rows"], 2)
        self.assertFalse(result["approval_eligible"])
        self.assertEqual(result["comparisons"]["Q60"]["B_vs_A"]["decision"], "hold")
        with self.assertRaises(ValueError):
            replay(source.replace(b"B,001", b"B,002"))
