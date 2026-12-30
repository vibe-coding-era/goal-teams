"""Real CLI handoff: published template contract, wiring, behavior and downstream stale state."""
from __future__ import annotations

import json
import sys
import unittest

from tests.test_gt import Repo
from tests.test_delivery_integration import graph, item


TEMPLATE = """from datetime import date
def allowed(day):
    return date.fromisoformat(day).year >= 2024
"""

PROBE = """import hashlib, json, runpy
from pathlib import Path
source = Path("src/date.py")
if __name__ == "__main__":
    fn = runpy.run_path(str(source))["allowed"]
    yes, no = fn("2024-02-29"), fn("2023-12-31")
    assert yes and not no
    proof = {"positive": {"input": "2024-02-29", "expected": True, "actual": yes},
             "negative": {"input": "2023-12-31", "expected": False, "actual": no},
             "uses": []}
"""

APP = """import sys, hashlib, json, runpy
from pathlib import Path
def refund(day):
    source = Path("src/date.py" if "--stale" not in sys.argv else "cached.py")
    active = runpy.run_path(str(source))
    version = hashlib.sha256(source.read_bytes()).hexdigest()
    return active["allowed"](day), version
"""

REFUND = """
yes, version = refund("2024-02-29")
no, _ = refund("2023-12-31")
assert yes and not no
proof = {"positive": {"input": "2024-02-29", "expected": True, "actual": yes},
         "negative": {"input": "2023-12-31", "expected": False, "actual": no},
         "uses": [{"template":"M1", "consumer":"F2.ui", "file":"src/date.py", "sha256":version}]}
"""


class FeatureChain(unittest.TestCase):
    def setUp(self):
        self.r = Repo(git=False)
        self.addCleanup(self.r.close)
        self.r.ok("init")
        self.r.ok("goal", "Refund date", "--mode", "tracked", "--impact", "config_change",
                  "--done", "date contract", "--done", "refund adopts date")
        self.r.write("src/date.py", TEMPLATE)
        self.r.write("cached.py", TEMPLATE + "# old version\n")
        self.r.write("src/refund.py", APP)
        self.r.write("tests/date.py", PROBE + 'print("GT_DELIVERY " + json.dumps(proof))\n')
        self.r.write("tests/refund.py", 'exec(open("src/refund.py").read())\n' + REFUND +
                     'print("GT_DELIVERY " + json.dumps(proof))\n')

    def apply(self):
        self.r.write("plan.json", json.dumps({"tasks": graph()}))
        self.r.ok("plan", "apply", "plan.json")

    def close(self, key):
        self.r.ok("task", "done", key)
        self.r.ok("review", key, "--by", "goal_reviewer", "--verdict", "pass", "--note", "checked")

    def probe(self, key, criterion, path, *args):
        return self.r.gt("run", key, "--kind", "business", "--name", criterion,
                         "--", sys.executable, path, *args)

    def wire(self):
        self.apply()
        self.r.ok("run", "M1.make", "--kind", "affected", "--", sys.executable, "src/date.py")
        self.close("M1.make")
        outcome = self.probe("M1.check", "criterion:C1", "tests/date.py")
        self.assertEqual(outcome.returncode, 0, outcome.stdout + outcome.stderr)
        self.close("M1.check")
        self.close("M1")
        self.r.ok("run", "F2.ui", "--kind", "affected", "--", sys.executable, "src/refund.py")
        self.close("F2.ui")

    def status(self):
        return json.loads(self.r.ok("graph", "status", "--json"))["delivery"]

    def test_live_adoption_then_upgrade(self):
        self.wire()
        self.assertEqual(self.status()["template"]["accepted"], 1)
        self.assertEqual(self.status()["adoption"]["accepted"], 0)
        outcome = self.probe("F2.verify", "criterion:C2", "tests/refund.py")
        self.assertEqual(outcome.returncode, 0, outcome.stdout + outcome.stderr)
        self.close("F2.verify")
        self.close("F2")
        self.assertEqual(self.status()["adoption"]["accepted"], 1)
        self.assertIn("1/1", self.r.ok("resume"))
        self.assertIn("1/1", (self.r.path / ".goal-teams/TaskList.md").read_text(encoding="utf-8"))
        self.r.write("src/date.py", TEMPLATE + "# new version\n")
        current = self.status()
        self.assertEqual(current["template"]["accepted"], 0)
        self.assertEqual(current["feature"]["accepted"], 0)
        self.assertEqual(current["adoption"]["accepted"], 0)
        self.assertNotEqual(self.r.gt("finish", "--no-rerun").returncode, 0)

    def test_stale_cache_and_static_import_are_not_adoption(self):
        self.wire()
        self.assertNotEqual(self.probe("F2.verify", "criterion:C2", "tests/refund.py", "--stale").returncode, 0)
        self.assertNotEqual(self.probe("F2.verify", "criterion:C2", "src/refund.py").returncode, 0)
        self.assertNotEqual(self.r.gt("task", "done", "F2").returncode, 0)
        self.assertEqual(self.status()["feature"]["accepted"], 0)

    def test_invalid_contracts_are_atomic(self):
        for i, changes in ((0, {"consumer_refs": ["task:F2"]}), (0, {"deps": ["F2"]}),
                           (1, {"parent": "M1.check"}), (3, {"scopes": ["src/**"]}),
                           (4, {"deps": []}), (5, {"requirement_refs": ["criterion:C1"]}),
                           (5, {"deps": []}), (3, {"tdd": True})):
            tasks = graph()
            tasks[i].update(changes)
            self.r.write("plan.json", json.dumps({"tasks": tasks}))
            before = len(self.r.events())
            result = self.r.gt("plan", "apply", "plan.json")
            self.assertNotEqual(result.returncode, 0, (i, changes))
            self.assertEqual(len(self.r.events()), before)

    def test_missing_producer_cannot_exit(self):
        (self.r.path / "src/date.py").unlink()
        self.apply()
        self.r.ok("run", "M1.make", "--kind", "affected", "--", sys.executable, "-c", "pass")
        self.assertNotEqual(self.r.gt("task", "done", "M1.make").returncode, 0)

    def test_unrelated_script_cannot_stand_in_for_a_probe(self):
        self.apply()
        self.r.ok("run", "M1.make", "--kind", "affected", "--", sys.executable, "src/date.py")
        self.close("M1.make")
        self.r.write("other.py", (self.r.path / "tests/date.py").read_text(encoding="utf-8"))
        self.assertNotEqual(self.probe("M1.check", "criterion:C1", "other.py").returncode, 0)

    def test_implementer_cannot_sign_for_the_parent_under_a_different_role(self):
        self.apply()
        def start(key, phase, member):
            request = dict(task=key, member=member, key=key, host="codex", actions=[phase])
            self.r.write(".goal-teams/request.json", json.dumps(request))
            row = json.loads(self.r.ok("dispatch", "start", "--file", ".goal-teams/request.json", "--json"))
            self.r.write(".goal-teams/fact.json", json.dumps(
                dict(kind="returned", instance="same", payload_sha256=row["payload_sha256"])))
            self.r.ok("dispatch", "record", row["id"], "--file", ".goal-teams/fact.json")
            return row["id"]
        start("M1.make", "implement", "goal_backend")
        self.r.ok("run", "M1.make", "--kind", "affected", "--", sys.executable, "src/date.py")
        self.close("M1.make")
        self.assertEqual(self.probe("M1.check", "criterion:C1", "tests/date.py").returncode, 0)
        self.close("M1.check")
        self.r.ok("task", "done", "M1")
        ident = start("M1", "review", "goal_reviewer")
        result = self.r.gt("review", "M1", "--by", "goal_reviewer", "--dispatch", ident,
                           "--verdict", "pass", "--note", "reviewed")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.status()["template"]["accepted"], 0)
