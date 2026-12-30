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

    def test_bad_batch_types_are_refused_before_any_signature(self):
        task = dict(task="T1", by="goal_reviewer", verdict="pass", note="verified", dispatch="D999", rebind="R999")
        self.ready()
        valid = dict(task="T1", by="goal_reviewer", verdict="pass", note="checked")
        before = self.r.events()
        for bad in (dict(task, note=3), dict(task, by=[]), dict(task, dispatch={}), dict(task, rebind=7),
                    dict(task, self="false"), None, {}, dict(valid, by=None), dict(valid, task=None),
                    dict(valid, verdict=None), dict(valid, verdict="typo"), dict(valid, by=" ")):
            with self.subTest(bad=bad):
                self.r.write(".goal-teams/input.json", json.dumps([valid, bad]))
                result = self.r.gt("review", "--file", ".goal-teams/input.json")
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(self.r.events(), before)
                self.assertIn("批量评审", result.stderr)
        self.r.write(".goal-teams/input.json", json.dumps([valid]))
        self.r.ok("review", "--file", ".goal-teams/input.json")
        self.assertEqual(len(self.r.events()), len(before) + 1)

    def test_current_independent_review_can_rebind_only_unchanged_local_evidence(self):
        from tests.test_delivery_integration import item
        from goalteams import checks, graph_contract

        def apply(*rows):
            self.r.write(".goal-teams/changes.json", json.dumps({"tasks": rows}))
            self.r.ok("plan", "apply", ".goal-teams/changes.json")

        def missing():
            state = checks.annotate(self.ctx().project, reduce(self.r.events()))
            task = state.tasks["T1"]
            return graph_contract._exit_problems(state, task, False, None) if task.complete else ["stale"]

        def rebind(row, ref, allowed=True):
            before = self.r.events()
            result = self.r.gt("review", "T1", "--by", row["member"], "--verdict", "pass", "--note",
                               "checked local inputs", "--dispatch", row["id"], "--rebind", ref)
            self.assertEqual(result.returncode == 0, allowed, result.stderr)
            if not allowed:
                self.assertEqual(before, self.r.events())
                self.assertTrue(missing())

        apply(item("T1", ["src/calc.py", "tests/test_calc.py"]), item("C", ["README.md"]))
        self.ready()
        first = self.returned("first", "first-reviewer")
        self.sign(first)
        receipt = self.r.events()[-1]["data"]["binds"]["receipts"][0]
        self.assertFalse(missing())
        self.r.write("README.md", "unrelated")
        apply(dict(id="C", accept="updated documentation"))
        self.assertTrue(missing(), "the old graph cannot approve this graph")
        self.sign(self.returned("implicit", "second-reviewer"))
        self.assertTrue(missing(), "a signature alone must not reuse prior receipts")
        current = self.returned("recheck", "third-reviewer")
        rebind(current, "R999", False)
        rebind(current, receipt)
        self.assertFalse(missing(), "fresh review bound the same local check")
        apply(dict(id="C", accept="another change to C"))
        rebind(self.returned("again", "fourth-reviewer"), receipt)
        self.assertFalse(missing(), "a second unrelated replan retains the original check")
        apply(dict(id="T1", accept="different result"))
        rebind(self.returned("changed", "last-reviewer"), receipt, False)

    def test_rule_rollback_prevents_rebinding_old_local_check(self):
        from tests.test_delivery_integration import item
        r = self.r
        r.write(".goal-teams/two.json", json.dumps({"tasks": [
            item("T1", ["src/calc.py", "tests/test_calc.py"]), item("C", ["README.md"])]}))
        r.ok("plan", "apply", ".goal-teams/two.json")
        r.write("README.md", "v1")
        r.ok("context", "add", "rule", "v1", "--link", "README.md")
        r.ok("run", "T1", "--kind", "affected", "--", sys.executable, "-c",
             "from pathlib import Path; assert Path('README.md').read_text() == 'v1'")
        r.ok("task", "done", "T1")
        self.sign(self.returned("before", "first-reviewer"))
        receipt = r.events()[-1]["data"]["binds"]["receipts"][0]
        r.write("README.md", "v0")
        r.ok("context", "add", "rule", "v0", "--link", "README.md")
        r.write(".goal-teams/next.json", '{"tasks":[{"id":"C","accept":"revised"}]}')
        r.ok("plan", "apply", ".goal-teams/next.json")
        row = self.returned("after", "next-reviewer")
        before = r.events()
        result = r.gt("review", "T1", "--by", row["member"], "--verdict", "pass", "--note",
                      "old check", "--dispatch", row["id"], "--rebind", receipt)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("重绑", result.stderr)
        self.assertEqual(r.events(), before)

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
