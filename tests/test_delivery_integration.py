"""Production CLI tests. Assertions use the end user's own observable contract."""
from __future__ import annotations

import json
import sys
import unittest

from tests.test_gt import Repo


def item(key, scope, *, parent=None, deps=(), category=None, consumers=(), check=False):
    result = dict(id=key, title=key, kind="review" if category or check else "ops", tdd=False,
                  scopes=scope, owner="goal_backend", validator="goal_reviewer",
                  accept="current behavior", exit="audit approved", deps=list(deps),
                  exit_condition=dict(required_receipt_types=["review"] if category else ["evidence", "review"],
                                      on_budget_exhaustion="blocked"))
    if parent:
        result["parent"] = parent
    if consumers:
        result["consumer_refs"] = list(consumers)
    if category or check:
        result["requirement_refs"] = ["criterion:" + key.split(".")[0].replace("M", "C").replace("F", "C")]
    if category:
        result["delivery_kind"] = category
    return result


def graph():
    return [item("M1", ["src/date.py", "tests/date.py"], category="template", consumers=["task:F2.ui"]),
            item("M1.make", ["src/date.py"], parent="M1"),
            item("M1.check", ["tests/date.py"], parent="M1", deps=["M1.make"], check=True),
            item("F2", ["src/refund.py", "tests/refund.py"], category="feature"),
            item("F2.ui", ["src/refund.py"], parent="F2", deps=["M1"]),
            item("F2.verify", ["tests/refund.py"], parent="F2", deps=["F2.ui"], check=True)]


class DeliveryIntegration(unittest.TestCase):
    def setUp(self):
        self.r = Repo(git=False)
        self.addCleanup(self.r.close)
        self.r.ok("init")
        self.r.ok("goal", "orders", "--mode", "tracked", "--impact", "config_change",
                  "--done", "date contract", "--done", "refund adopts date")

    def test_template_is_a_dependency_not_a_nested_feature(self):
        self.r.write("plan.json", json.dumps({"tasks": graph()}))
        r = self.r.gt("plan", "apply", "plan.json")
        self.assertEqual(r.returncode, 0, "valid two-layer plan rejected: " + r.stderr)
        self.assertNotEqual(self.r.gt("task", "start", "F2.ui", "--force").returncode, 0)
        self.r.ok("task", "start", "M1.make")
        progress = json.loads(self.r.ok("graph", "status", "--json"))["delivery"]
        self.assertEqual(progress["feature"], {"accepted": 0, "total": 1})
        self.assertEqual(progress["adoption"]["total"], 1)

    def test_reflection_replay_preserves_notes(self):
        args = ("reflect", "Wrong cache key on refund page", "--action", "verify current key")
        self.r.ok(*args)
        md = self.r.path / ".goal-teams/loop-review.md"
        md.write_text("Manual note\n", encoding="utf-8")
        self.r.ok(*args)
        events = [e for e in self.r.events() if e["type"] == "reflect"]
        self.assertEqual(len(events), 1, "replay duplicated a reflection")
        restored = md.read_text(encoding="utf-8")
        self.assertIn("Manual note", restored)
        self.assertEqual(restored.count("Wrong cache key"), 1)
        self.assertFalse((self.r.path / "LOOP.md").exists())

    def test_armed_request_cannot_be_signed_by_ordinary_review(self):
        self.r.write("plan.json", json.dumps({"tasks": [item("A", ["src/calc.py"])]}))
        self.r.ok("plan", "apply", "plan.json")
        self.r.ok("run", "A", "--kind", "affected", "--", sys.executable, "-c", "assert 1+1 == 2")
        self.r.ok("task", "done", "A")
        self.r.write(".goal-teams/request.json", json.dumps({
            "task": "A", "key": "check-order", "member": "goal_reviewer",
            "host": "codex", "actions": ["review"]}))
        start = self.r.gt("dispatch", "start", "--file", ".goal-teams/request.json", "--json")
        self.assertEqual(start.returncode, 0, "managed request refused: " + start.stderr)
        started = json.loads(start.stdout)
        review = ("review", "A", "--by", "goal_reviewer", "--verdict", "pass", "--note", "calculator evidence")
        self.assertNotEqual(self.r.gt(*review).returncode, 0)
        self.r.write(".goal-teams/fact.json", json.dumps(
            dict(kind="returned", instance="review01", payload_sha256=started["payload_sha256"])))
        self.r.ok("dispatch", "record", started["id"], "--file", ".goal-teams/fact.json")
        self.r.ok(*review, "--dispatch", started["id"])
        self.assertNotEqual(self.r.gt(*review, "--dispatch", started["id"]).returncode, 0)
