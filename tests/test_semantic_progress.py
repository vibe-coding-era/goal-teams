import unittest
from tests.test_v295_completion import snapshot, judge_snapshot
from goalteams import supervisor


class SemanticProgress(unittest.TestCase):
    def setUp(self):
        self.snap = snapshot("config_change")
        self.state = self.snap.state
        self.state.tasks["T1"].state = "in_progress"
        self.result = judge_snapshot(self.snap)

    def step(self, value):
        n = self.state.round
        self.result.reasons = ["log R%d: temporary note" % n]
        self.result.gates["affected"] = value
        self.state.receipts[str(n)] = {"seq": n + 50, "id": "R%d" % n, "type": "run",
            "round": n, "task": "T1", "cmd": ["same"], "kind": "affected",
            "code_digest": "code", "passed": value == "passed"}
        d = supervisor.decide(self.state, self.result, {"rounds": 8}, n)
        self.state.loop_next.append(d)
        self.state.round += 1
        return d["decision"]

    def test_repeated_pass_stalls(self):
        self.assertEqual([self.step("passed") for _ in range(2)], ["continue", "stalled"])

    def test_repeated_failure_stalls(self):
        self.assertEqual([self.step("failed") for _ in range(2)], ["continue", "stalled"])

    def test_repair_then_abab(self):
        self.assertEqual([self.step(v) for v in ("failed", "passed", "failed", "passed")],
                         ["continue"] * 3 + ["stalled"])
