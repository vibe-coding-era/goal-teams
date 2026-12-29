"""Independent verdicts. The synthetic cases never run as product acceptance tests."""
import contextlib
import io
import json
import unittest
from pathlib import Path
from unittest import mock

from tools import acceptance as tool


def fixture(name):
    return json.loads(Path(__file__).with_name(name + ".json").read_text(encoding="utf-8"))


class Verdicts(unittest.TestCase):
    def invoke(self, outcome, status="passed"):
        class Probe(unittest.TestCase):
            def exercise(self):
                if outcome == "failure":
                    self.fail("known failure")
                if outcome == "mixed":
                    self.addCleanup(lambda: 1/0)
                    self.skipTest("not available")
                if outcome == "skip":
                    self.skipTest("not available")
                if outcome == "error":
                    raise RuntimeError("broken")

        def resolve(ref):
            if outcome == "missing":
                raise AttributeError(ref)
            return Probe, "exercise"

        data = {"items": [dict(id=key, behavior="probe", reviews=["QA"], tests=["probe"],
                               status=status if key == "AC01" else "not_required",
                               reason="fixture") for key in tool.EXPECTED_IDS]}
        codes, outputs = [], []
        with mock.patch.object(tool, "load", return_value=data), mock.patch.object(tool, "resolve", resolve):
            for fmt in ([], ["--table"], ["--json"]):
                stream = io.StringIO()
                with contextlib.redirect_stdout(stream):
                    codes.append(tool.main(["--run", *fmt]))
                outputs.append(stream.getvalue())
        return codes, outputs

    def test_known_failure_all_formats(self):
        codes, outputs = self.invoke("failure")
        self.assertEqual(codes, [1, 1, 1], "failure must block all formats")
        self.assertTrue(all("AC01" in line for line in outputs))
        self.assertEqual(json.loads(outputs[-1])[0]["actual"], "failed")

    def test_controls(self):
        for case, status, expected in [("ok", "passed", "passed"), ("ok", "partial", "partial"),
                                       ("skip", "passed", "not_run"), ("error", "passed", "failed"),
                                       ("mixed", "passed", "failed")]:
            with self.subTest(case=case, status=status):
                codes, outputs = self.invoke(case, status)
                self.assertEqual(codes, [int(expected != status)] * 3)
                rows = json.loads(outputs[-1])
                self.assertEqual((len(rows), rows[0]["actual"], rows[1]["actual"]), (36, expected, "not_required"))
        codes, outputs = self.invoke("missing")
        self.assertTrue(all(codes))
        self.assertIn("AC01", str(json.loads(outputs[-1])))
        self.assertEqual(tool.settle({"status":"passed","tests":["first","retry"]},
                                     {"first":"failed","retry":"passed"}), "failed")

    def test_frozen_inputs(self):
        data = fixture("intent_cases")
        self.assertEqual(len({r["id"] for r in data["cases"]}), 25)
        self.assertEqual(sum(r.get("scored", True) for r in data["cases"]), 24)
        actual = [tuple(data["oracle"][k][1:]) for k in "MYH"]
        expected = [("month", 0), ("year", 7), (None, None)]
        self.assertEqual(actual, expected)
        for result in [[actual[0]] * 3] * 4:
            self.assertEqual([i for i in range(3) if result[i] != expected[i]], [1, 2])
        matrix = fixture("plan_interleavings")
        self.assertEqual(len({r["id"] for r in matrix}), 12)
        self.assertEqual({r["id"] for r in matrix if r["conflict"]},
                         set("add_item edit_item over_limit title priority accept goal_stopped".split()))
