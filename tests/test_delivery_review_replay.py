"""Real finish, independent signatures, late host evidence and legacy manifests."""
from argparse import Namespace
import json
import shlex
import sys
import unittest
from unittest.mock import patch

from tests.test_gt import FIXED, TEST_NEW, UNITTEST, Repo, medium_goal
from goalteams import dispatch, dispatch_cli, ledger
from goalteams.context import Ctx
from goalteams.state import reduce
from goalteams.util import GTError


class Replay(unittest.TestCase):
    def setUp(self):
        self.r = Repo(git=False)
        self.addCleanup(self.r.close)
        self.r.write("src/calc.py", FIXED)
        self.r.write("tests/test_calc.py", TEST_NEW)
        medium_goal(self.r, tdd=False)
        self.r.ok("plan", "apply")

    def ctx(self):
        return Ctx(Namespace(root=str(self.r.path)))

    def returned(self, key, instance, action="review", model="X"):
        task, member = {"review": ("T1", "goal_reviewer"), "audit": ("@goal", "goal_completion_auditor"),
                        "implement": ("T1", "goal_backend")}[action]
        row = dispatch_cli.start(self.ctx(), dict(key=key, task=task, member=member,
                                                  actions=[action], host="codex", model=model))
        dispatch_cli.submit(self.ctx(), row, lambda *_: None)
        return dispatch_cli.record(self.ctx(), row["id"], dict(payload_sha256=row["payload_sha256"],
                                                               instance=instance, kind="returned"))

    def sign(self, row, ok=True):
        args = ("review", row["task"], "--by", row["member"], "--verdict", "pass", "--note",
                "verified addition and boundaries", "--dispatch", row["id"])
        if ok:
            self.r.ok(*args)
            self.assertEqual(self.r.events()[-1]["data"]["assurance"], "correlated_reviewer")
        else:
            before = self.r.events()
            result = self.r.gt(*args)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("独审", result.stderr)
            self.assertEqual(self.r.events(), before)

    def ready(self):
        self.r.ok("run", "T1", "--kind", "affected", "--", *UNITTEST)
        self.r.ok("task", "done", "T1")
        self.r.ok("rerun")

    def test_roles_and_models_cannot_create_a_new_identity(self):
        self.returned("write", "author", "implement")
        self.ready()
        self.sign(self.returned("review-author", "author", model="Y"), False)
        self.sign(self.returned("review-other", "reviewer"))
        self.sign(self.returned("audit-reviewer", "reviewer", "audit", model="Z"), False)
        self.sign(self.returned("audit-author", "author", "audit", model="Z"), False)
        self.sign(self.returned("audit-other", "auditor", "audit"))
        self.r.ok("finish", "--no-rerun")

    def test_late_dispute_blocks_reference_and_release_until_resolved(self):
        self.ready()
        review = self.returned("review", "reviewer")
        self.sign(review)
        self.sign(self.returned("verify", "auditor", "audit"))
        self.r.ok("finish", "--no-rerun")
        before = self.r.events()
        self.assertEqual(before[-1]["type"], "goal.finished")
        self.r.ok("goal", "new work", "--mode", "tracked", "--done", "unrelated")
        ref = {"upstream": [review["id"]]}
        self.assertTrue(dispatch.valid_upstream(reduce(self.r.events()), ref))
        fact = dict(instance="reviewer", payload_sha256=review["payload_sha256"], source="host", interval="full")
        problem = dispatch_cli.record(self.ctx(), review["id"], dict(fact, kind="dispute", evidence="same author"),
                                      verified=True)
        state = reduce(self.r.events())
        self.assertFalse(dispatch.valid_upstream(state, ref))
        self.assertFalse(dispatch.problems(state))
        self.assertTrue(dispatch.problems(state, release=True))
        self.assertIn(review["id"], self.r.gt("check", "--release").stdout)
        dispatch_cli.record(self.ctx(), review["id"], dict(fact, kind="resolve", addresses=problem["disputed"],
                                                           evidence="separate identities"), verified=True)
        state = reduce(self.r.events())
        self.assertFalse(dispatch.problems(state, release=True))
        self.assertTrue(dispatch.valid_upstream(state, ref))
        self.assertFalse(dispatch.valid_upstream(state, {"upstream": ["missing"]}))
        self.assertEqual(self.r.events()[:len(before)], before)
        self.assertEqual(sum(e["type"] == "goal.finished" for e in self.r.events()), 1)

    def test_late_effect_can_be_checked_by_original_number_after_finish(self):
        self.r.ok("auth", "grant", "--actions", "push", "--scope", "local marker only")
        command = [sys.executable, "-c", "from pathlib import Path; raise SystemExit(int(not Path('.goal-teams/effect').exists()))"]
        op = json.loads(self.r.ok("operation", "prepare", "--action", "push", "--target", "test",
                                  "--readback", shlex.join(command), "--json"))["id"]
        self.r.ok("operation", "dispatch", op, "--", sys.executable, "-c", "pass")
        self.assertNotEqual(self.r.gt("operation", "confirm", op).returncode, 0)
        self.assertEqual(reduce(self.r.events()).operations[op]["state"], "failed")
        self.ready()
        self.sign(self.returned("review", "reviewer"))
        self.r.ok("finish", "--no-rerun")
        self.r.write(".goal-teams/effect", "delayed arrival")
        denied = self.r.gt("operation", "reconcile", op, "--", sys.executable, "-c",
                           "from pathlib import Path; Path('.goal-teams/replayed').touch()")
        self.assertFalse((self.r.path / ".goal-teams/replayed").exists())
        self.assertNotEqual(denied.returncode, 0)
        self.r.ok("operation", "reconcile", op)
        self.assertEqual(reduce(self.r.events()).operations[op]["state"], "confirmed")
        for kind in ("operation.dispatched", "goal.finished"):
            self.assertEqual(sum(e["type"] == kind for e in self.r.events()), 1)


class LegacyReader(unittest.TestCase):
    def test_first_managed_write_protects_the_original_history(self):
        for schema in ledger.EVENT_SCHEMAS:
            with self.subTest(schema=schema):
                repo = Repo(git=False)
                self.addCleanup(repo.close)
                project = ledger.Project(repo.path)
                with patch.object(ledger, "EVENT_SCHEMA", schema):
                    ledger.init_state(project, None, None)
                    project.append("init", {}, "lead")
                    project.append("goal", dict(id="G1", title="old", mode="tracked", bound_delivery=True), "lead")
                history = project.ledger_path.read_bytes()
                manifest = project.manifest()
                self.assertEqual(manifest["required_capabilities"], ["bound_delivery"])
                self.assertEqual([e["schema"] for e in project.events()], [schema] * 2)
                self.assertEqual(reduce(project.events()).goal["title"], "old")
                self.assertEqual(project.manifest(), manifest)
                self.assertEqual(project.ledger_path.read_bytes(), history)
                atomic_json = project._atomic_json
                observed = []

                def before_journal(path, data):
                    if path == ctx.project.journal_path:
                        observed.append(project.manifest()["required_capabilities"])
                        self.assertEqual(project.ledger_path.read_bytes(), history)
                    atomic_json(path, data)

                ctx = Ctx(Namespace(root=str(repo.path)))
                with patch.object(ctx.project, "_atomic_json", side_effect=before_journal):
                    dispatch_cli.amend(ctx, dict(reason="hold", deny=["push"]))
                self.assertEqual(observed, [["bound_delivery", "managed_dispatch"]])
                self.assertTrue(dispatch.denied(reduce(project.events()), "push"))
                upgraded = project.ledger_path.read_bytes()
                self.assertTrue(upgraded.startswith(history))
                with patch.object(ledger, "READER_CAPABILITIES", frozenset({"bound_delivery"})):
                    legacy = ledger.Project(repo.path)
                    with self.assertRaises(GTError):
                        legacy.events()
                    with self.assertRaises(GTError):
                        legacy.append("report", {}, "lead")
                self.assertEqual(project.ledger_path.read_bytes(), upgraded)
                self.assertFalse(project.verify())
