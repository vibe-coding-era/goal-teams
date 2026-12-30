"""Use the installed CLI entry path, including dispatch, recovery and observer roles."""
from __future__ import annotations

import json
import sys
import unittest

from tests.test_gt import Repo
from tests.test_delivery_integration import item


class RealCommand(unittest.TestCase):
    def setUp(self):
        self.r = Repo(git=False)
        self.addCleanup(self.r.close)
        self.r.ok("init")
        self.r.ok("goal", "test", "--mode", "tracked", "--impact", "config_change")
        self.r.write("p.json", json.dumps({"tasks": [item("A", ["src/calc.py"])]}))
        self.r.ok("plan", "apply", "p.json")

    def call(self, *args, data):
        self.r.write(".goal-teams/input.json", json.dumps(data))
        return json.loads(self.r.ok(*args, "--json", "--file", ".goal-teams/input.json"))

    def test_routing_preview_and_real_command_identity(self):
        request = dict(task="A", member="goal_backend", host="codex", actions=["affected"], key="build")
        before = self.r.events()
        self.assertEqual(self.call("route", data=request)[0]["actions"], ["affected"])
        self.assertEqual(self.r.events(), before)
        row = self.call("dispatch", "start", data=request)
        self.assertIn("--dispatch " + row["id"], row["payload"])
        self.assertNotIn("gt task done", row["payload"])
        args = ("run", "A", "--kind", "affected", "--as", "goal_backend", "--dispatch", row["id"],
                "--", sys.executable, "-c", "print(123)")
        self.assertNotEqual(self.r.gt(*args).returncode, 0)
        fact = dict(payload_sha256=row["payload_sha256"], instance="worker")
        self.call("dispatch", "record", row["id"], data=dict(fact, kind="accepted"))
        self.r.ok(*args)
        self.assertNotEqual(self.r.gt(*args).returncode, 0)
        start, run = [e["data"] for e in self.r.events() if e["type"] in ("run.started", "run")]
        self.assertEqual(start["graph_context"]["payload_sha256"], row["payload_sha256"])
        self.assertEqual(run["instance"], "worker")
        self.assertEqual(run["dispatch"], row["id"])
        self.call("dispatch", "record", row["id"], data=dict(fact, kind="returned"))
        self.r.ok("task", "done", "A")

    def test_managed_audit_expires_after_supplemental_evidence(self):
        self.call("dispatch", "amend", data=dict(reason="no publish", deny=["push"]))
        self.r.ok("goal", "--add-done", "script works")
        self.r.ok("goal", "accept", "--item", "C1", "--result", "pass", "--quote", "confirmed")
        command = ("run", "A", "--kind", "affected", "--", sys.executable, "-c", "pass")
        self.r.ok(*command)
        self.r.ok("task", "done", "A")
        self.r.ok("review", "A", "--by", "goal_reviewer", "--verdict", "pass", "--note", "reviewed")
        audit = ("review", "@goal", "--by", "goal_completion_auditor", "--verdict", "pass", "--note", "audit")
        self.r.ok(*audit)
        self.r.ok(*command)
        result = self.r.gt("check")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("审计后验收依据已变", result.stdout)
        self.assertNotEqual(self.r.gt("loop", "decide", "stop", "--outcome", "achieved").returncode, 0)
        self.assertFalse([e for e in self.r.events() if e["type"] == "goal.finished"])
        self.r.ok(*audit)
        self.r.ok("loop", "decide", "stop")
        self.assertEqual(len([e for e in self.r.events() if e["type"] == "goal.finished"]), 1)

    def test_replanning_cannot_drop_a_required_review(self):
        self.call("dispatch", "amend", data=dict(reason="require independent review", constraints=[
            dict(action="review", member="goal_reviewer", require_member=True)]))
        self.r.write("remove.json", json.dumps({"tasks": [{"id": "A", "validator": None}]}))
        before = self.r.events()
        self.assertNotEqual(self.r.gt("plan", "apply", "remove.json").returncode, 0)
        self.assertEqual(before, self.r.events())

    def complete(self):
        self.r.ok("goal", "--add-done", "script works")
        self.r.ok("goal", "accept", "--item", "C1", "--result", "pass", "--quote", "confirmed")
        self.r.ok("run", "A", "--kind", "affected", "--", sys.executable, "-c", "pass")
        self.r.ok("task", "done", "A")
        self.r.ok("review", "A", "--by", "goal_reviewer", "--verdict", "pass", "--note", "reviewed")

    def test_session_only_uses_the_finish_transaction(self):
        self.complete()
        data = json.loads(self.r.ok("dispatch", "claim", "--host", "codex", "--holder", "controller", "--json"))
        self.r.ok("loop", "decide", "stop", "--outcome", "achieved",
                  env=dict(GT_SESSION_HOLDER="controller", GT_SESSION_EPOCH=str(data["epoch"])))
        self.assertEqual(self.r.events()[-1]["type"], "goal.finished")

    def test_audit_is_bound_to_head_even_without_file_changes(self):
        from tests.test_gt import HAS_GIT
        if not HAS_GIT:
            self.skipTest("git required")
        self.r = Repo()
        self.addCleanup(self.r.close)
        self.r.ok("init")
        self.r.ok("goal", "test", "--mode", "tracked", "--impact", "config_change")
        self.r.write(".goal-teams/p.json", json.dumps({"tasks": [item("A", ["src/calc.py"])]}))
        self.r.ok("plan", "apply", ".goal-teams/p.json")
        self.call("dispatch", "amend", data=dict(reason="no publish", deny=["push"]))
        self.complete()
        self.r.ok("review", "@goal", "--by", "goal_completion_auditor", "--verdict", "pass", "--note", "audit")
        self.r.ok("check")
        self.r.run_git("commit", "--allow-empty", "-qm", "second")
        self.assertNotEqual(self.r.gt("finish", "--no-rerun").returncode, 0)
