"""Managed CLI contracts on isolated workspaces (Q02, Q19–31, Q36, Q75)."""
from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor
import os
import sys
import unittest
from unittest.mock import patch

from tests.test_gt import FIXED, TEST_NEW, UNITTEST, Repo, medium_goal
from goalteams import dispatch, dispatch_cli, evidence, operations
from goalteams.context import Ctx
from goalteams.state import reduce
from goalteams.util import GTError


class Managed(unittest.TestCase):
    def setUp(self):
        self.repo = Repo(git=False)
        self.addCleanup(self.repo.close)
        medium_goal(self.repo, tdd=False)
        self.repo.ok("plan", "apply")

    def ctx(self, **kwargs):
        return Ctx(Namespace(root=str(self.repo.path), **kwargs))

    def state(self):
        return reduce(self.repo.events())

    def start(self, key="work", member="goal_backend", actions=("implement",), task="T1", **kwargs):
        request = {"key": key, "task": task, "member": member, "host": "codex",
                   "actions": list(actions), **kwargs}
        return dispatch_cli.start(self.ctx(), request)

    def record(self, row, kind, instance="instance-A", trusted=False, **fields):
        return dispatch_cli.record(self.ctx(), row["id"], {"payload_sha256": row["payload_sha256"],
                                   "kind": kind, "instance": instance, **fields}, verified=trusted)

    def verified_red(self, strict=False):
        self.repo.ok("task", "edit", "T1", "--tdd", "on")
        if strict:
            self.repo.write(".goal-teams/spec.json", '{"tasks":[{"id":"T1","exit_condition":'
                            '{"required_receipt_types":["tdd","review"],"on_budget_exhaustion":"blocked"}}]}')
            self.repo.ok("plan", "apply", ".goal-teams/spec.json")
        else:
            self.repo.ok("plan", "apply")
        self.repo.write("tests/test_calc.py", TEST_NEW)
        row = self.start("before", actions=["red"])
        self.record(row, "accepted")
        self.repo.ok("tdd", "red", "T1", "--test", "tests/test_calc.py", "--expect", "AssertionError",
                     "--as", "goal_backend", "--dispatch", row["id"], "--", *UNITTEST)
        self.record(row, "returned")
        red = self.state().open_red("T1")
        self.assertEqual(red["outcome"], "red_verified")
        return red

    def test_red_cannot_authorize_a_narrowed_task(self):
        self.verified_red()
        self.repo.write(".goal-teams/revise.json", '{"tasks":[{"id":"T1","scopes":["src/calc.py"]}]}')
        self.repo.ok("plan", "apply", ".goal-teams/revise.json")
        before = self.repo.events()
        with self.assertRaisesRegex(GTError, "Red"):
            self.start("new", actions=["implement", "green"])
        self.assertEqual(before, self.repo.events())

    def test_pm_green_cannot_bypass_a_narrowed_task(self):
        self.verified_red()
        self.repo.write(".goal-teams/revise.json", '{"tasks":[{"id":"T1","scopes":["src/calc.py"]}]}')
        self.repo.ok("plan", "apply", ".goal-teams/revise.json")
        self.repo.write("src/calc.py", FIXED)
        before = self.repo.events()
        result = self.repo.gt("tdd", "green", "T1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Red", result.stderr)
        self.assertEqual(before, self.repo.events())

    def test_changed_test_blocks_new_dispatch_and_previously_accepted_green(self):
        self.verified_red()
        self.repo.write("tests/test_calc.py", TEST_NEW + "# revised test\n")
        before = self.repo.events()
        with self.assertRaisesRegex(GTError, "Red"):
            self.start("changed", actions=["green"])
        self.assertEqual(before, self.repo.events())
        self.repo.write("tests/test_calc.py", TEST_NEW)
        row = self.start("fresh", actions=["green"])
        self.record(row, "accepted")
        self.repo.write("tests/test_calc.py", TEST_NEW + "# revised again\n")
        before = self.repo.events()
        failed = self.repo.gt("tdd", "green", "T1", "--as", "goal_backend", "--dispatch", row["id"])
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("Red", failed.stderr)
        self.assertEqual(before, self.repo.events(), "stale Green must not start or consume budget")

    def test_red_is_rechecked_after_green_command_resolution(self):
        import contextlib
        import io
        from goalteams import cli, runner
        self.verified_red()
        row = self.start("green", actions=["green"])
        self.record(row, "accepted")
        self.repo.write("src/calc.py", FIXED)
        resolve = runner._resolve

        def revise(argv):
            self.repo.write("tests/test_calc.py", TEST_NEW + "# revised before launch\n")
            return resolve(argv)

        with patch.object(runner, "_resolve", revise), contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(["--root", str(self.repo.path), "tdd", "green", "T1", "--as", "goal_backend",
                             "--dispatch", row["id"]])
        self.assertNotEqual(code, 0)
        self.assertEqual(self.state().latest_green("T1")["exit_code"], 126)
        self.assertFalse(self.state().running)

    def test_unchanged_red_remains_usable_after_unrelated_replan(self):
        red = self.verified_red(strict=True)
        self.repo.ok("task", "add", "other", "separate", "--owner", "goal_docs", "--kind", "doc",
                     "--validator", "goal_reviewer", "--scope", "README.md", "--accept", "readable", "--exit", "review")
        self.repo.ok("plan", "apply")
        row = self.start("new", actions=["implement", "green"])
        self.assertNotEqual(row["graph_digest"], red["graph_digest"])
        self.record(row, "accepted")
        self.repo.write("src/calc.py", FIXED)
        self.repo.ok("tdd", "green", "T1", "--as", "goal_backend", "--dispatch", row["id"])
        green = self.state().latest_green("T1")
        self.assertEqual((green["outcome"], green["red"], green["test_digest"]),
                         ("green_ok", red["id"], red["test_digest"]))
        self.record(row, "returned")
        self.repo.ok("task", "done", "T1")
        self.repo.ok("review", "T1", "--by", "goal_reviewer", "--verdict", "pass")
        from goalteams import checks, graph_contract
        current = checks.annotate(self.ctx().project, self.state())
        self.assertTrue(current.tasks["T1"].complete)
        self.assertFalse(graph_contract._exit_problems(current, current.tasks["T1"], False, None))

    def test_one_claim_on_concurrent_retries(self):
        with ThreadPoolExecutor(max_workers=10) as pool:
            rows = list(pool.map(lambda _: self.start(), range(10)))
        self.assertEqual(sum(r["granted"] for r in rows), 1)
        self.assertEqual(sum("payload" in r for r in rows), 1)
        self.assertEqual(len(self.state().dispatches), 1)
        with self.assertRaises(GTError):
            self.start(model="different")
        dispatch_cli.amend(self.ctx(), {"deny": ["implement"], "reason": "pause writes"})
        with self.assertRaises(GTError):
            self.start()

    def test_readers_cannot_write_exempt_events(self):
        row = self.start("read", "goal_reviewer", ["investigate"])
        self.record(row, "accepted")
        before = self.repo.events()
        for command in (["report"], ["reflect", "new idea"], ["propose", "--kind", "budget", "--text", "more"]):
            with self.subTest(command=command):
                result = self.repo.gt(*command, "--as", "goal_reviewer")
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(before, self.repo.events())
        self.repo.ok("reflect", "operator records the review")

    def test_required_investigation_can_start_before_its_own_evidence(self):
        dispatch_cli.amend(self.ctx(), dict(task="T1", reason="must inspect", constraints=[
            dict(action="investigate", member="goal_reviewer", require_member=True)]))
        self.assertTrue(dispatch.work_problems(self.state(), "T1"))
        row = self.start("investigate", "goal_reviewer", ["investigate"])
        self.assertTrue(dispatch.work_problems(self.state(), "T1"))
        self.record(row, "returned")
        self.assertFalse(dispatch.work_problems(self.state(), "T1"))

    def test_read_only_and_write_occupancy(self):
        row = self.start(resources=["db"])
        self.record(row, "accepted")
        self.record(row, "stopping")
        with self.assertRaises(GTError):
            self.start("next")
        with self.assertRaises(GTError):
            self.start("read", "goal_reviewer", ["investigate"], resources=["db"])
        read = dispatch_cli.start(self.ctx(), dict(key="read", member="goal_reviewer", task="T1",
                                                    host="codex", actions=["investigate"]),
                                  host_facts={"immutable_snapshot": "a" * 64})
        self.record(read, "returned", "instance-B")
        with self.assertRaises(GTError):
            self.record(row, "stopped")
        self.record(row, "stopped", trusted=True, evidence="termination")
        self.assertTrue(self.start("next", retry_of=row["id"])["granted"])

    def test_facts_bind_to_workspace_and_instance(self):
        a = self.start("a", "goal_reviewer", ["investigate"])
        b = self.start("b", "goal_reviewer", ["investigate"])
        self.record(a, "accepted")
        self.record(b, "accepted", "instance-B")
        for instance in ("instance-B", None):
            with self.assertRaises(GTError):
                self.record(a, "returned", instance)
        for facts in ({"payload_sha256": b["payload_sha256"], "kind": "returned", "instance": "instance-A"},
                      {"payload_sha256": a["payload_sha256"], "kind": "returned", "instance": "instance-A", "verified": True}):
            with self.assertRaises(GTError):
                dispatch_cli.record(self.ctx(), a["id"], facts)
        self.record(a, "returned")
        before = self.repo.events()
        self.record(a, "returned")
        self.assertEqual(self.repo.events(), before)
        self.assertEqual(self.state().dispatches[b["id"]]["state"], "accepted")

    def test_unknown_and_replacement(self):
        a = self.start()
        self.record(a, "unknown")
        with self.assertRaises(GTError):
            self.start("next")
        self.assertNotEqual(self.repo.gt("goal", "new", "--replace", "--reason", "rename").returncode, 0)
        self.assertIn("managed_dispatch", self.ctx().project.manifest()["required_capabilities"])
        self.record(a, "unsent", trusted=True, revoked=True, evidence="host:never-admitted")
        self.assertEqual(dispatch_cli.status(self.ctx(id=None))["used"], 0)
        self.assertFalse(self.start()["granted"])

    def test_cannot_disguise_double_failure(self):
        for i in range(2):
            row = self.start("k%d" % i)
            self.record(row, "accepted")
            self.record(row, "failed", reason="same")
        with self.assertRaisesRegex(GTError, "连续失败"):
            self.start("renamed")

    def test_pilot_is_opt_in_and_does_not_eat_review_reserve(self):
        dispatch_cli.amend(self.ctx(), {"pilot": True, "reserve": 8, "reason": "budget"})
        with self.assertRaisesRegex(GTError, "试点"):
            self.start()
        self.assertEqual(self.state().dispatches, {})
        dispatch_cli.amend(self.ctx(), {"reserve": 1, "reason": "replanned"})
        rows = [self.start("k%d" % i, "goal_reviewer", ["investigate"]) for i in range(3)]
        with self.assertRaisesRegex(GTError, "并发"):
            self.start("fourth", "goal_reviewer", ["investigate"])
        for row in rows:
            self.record(row, "rejected", None)
        for i in range(4):
            self.record(self.start("extra%d" % i, "goal_reviewer", ["investigate"]), "rejected", None)
        with self.assertRaisesRegex(GTError, "试点"):
            self.start("last")
        with self.assertRaises(GTError):
            dispatch_cli.amend(self.ctx(), {"pilot": False, "reason": "bypass"})

    def test_cannot_self_attest_actual_model_or_separation(self):
        for args in ({"requires_actual": True, "model": "X", "readback": True},
                     {"exclusive": True, "model": "X", "isolated": True},
                     {"cross_domain": True}, {"native_digest": "fake"}):
            with self.assertRaises(GTError):
                self.start(**args)
        self.assertFalse(self.state().dispatches)

    def prepare_review(self):
        self.repo.ok("run", "T1", "--kind", "affected", "--", sys.executable, "-c", "pass")
        self.repo.ok("task", "done", "T1")
        row = self.start("check", "goal_reviewer", ["review"])
        if row["requested"] != "inherit":
            dispatch_cli.submit(self.ctx(), row, lambda *_: None)
        self.record(row, "returned")
        return row

    def approve(self, row):
        return evidence.record_review(self.ctx(dispatch=row["id"]), row["task"], row["member"],
                                      "pass", "Review against initial snapshot", False)

    def test_review_rejects_changed_scope_and_unbound_bypass(self):
        row = self.prepare_review()
        with self.assertRaises(GTError):
            evidence.record_review(self.ctx(), "T1", "goal_reviewer", "pass", "no reference", False)
        self.repo.write("src/calc.py", "def add(a, b): return a + b")
        with self.assertRaisesRegex(GTError, "快照"):
            self.approve(row)
        self.assertFalse(self.state().tasks["T1"].reviews)

    def test_signed_review_and_late_adverse_fact(self):
        self.session("claim")
        with patch.dict(os.environ, GT_SESSION_EPOCH="1", GT_SESSION_HOLDER="operator"):
            row = self.prepare_review()
            self.approve(row)
            self.session("release")
        self.assertFalse(dispatch.problems(self.state()))
        self.record(row, "dispute", reason="untrusted text")
        self.assertFalse(dispatch.problems(self.state()))
        self.record(row, "dispute", trusted=True, source="host", interval="full",
                    evidence="same author and reviewer")
        self.assertTrue(dispatch.problems(self.state(), "T1"))
        self.assertFalse(dispatch.problems(self.state(), "T2"))
        self.assertEqual(len(self.state().tasks["T1"].reviews), 1)

    def test_goal_review_cannot_switch_target(self):
        self.approve(self.prepare_review())
        row = self.start("audit", "goal_completion_auditor", ["audit"], task="@goal")
        self.record(row, "returned", "auditor")
        self.repo.write("src/new.py", "new=True")
        with self.assertRaisesRegex(GTError, "快照"):
            self.approve(row)

    def session(self, sub, holder="operator"):
        return dispatch_cli._session(self.ctx(sub=sub, host="claude", holder=holder, epoch=1))

    def test_one_holder_and_fenced_takeover(self):
        self.assertEqual(self.session("claim")["epoch"], 1)
        self.assertEqual(self.session("claim")["epoch"], 1)
        with self.assertRaises(GTError):
            self.session("claim", "other")
        with self.assertRaises(GTError):
            self.start()
        with patch.dict(os.environ, GT_SESSION_EPOCH="1", GT_SESSION_HOLDER="operator"):
            self.start()
            with self.assertRaises(GTError):
                self.session("release")

    def test_withdrawal_does_not_fake_confirmation(self):
        self.repo.ok("auth", "grant", "--actions", "push", "--scope", "local")
        self.repo.ok("operation", "prepare", "--action", "push", "--target", "test sink",
                     "--required", "--readback", "unused")
        op = next(iter(self.state().operations))
        with self.assertRaises(GTError):
            operations.cmd_withdraw(self.ctx(operation=op, reason="not allowed", as_="goal_backend"))
        operations.cmd_withdraw(self.ctx(operation=op, reason="operator cancelled"))
        self.assertEqual(self.state().operations[op]["state"], "withdrawn")
        self.assertFalse(operations.completion_reasons(self.state())[0])
        self.assertNotEqual(self.repo.gt("operation", "dispatch", op, "--", sys.executable, "-c", "pass").returncode, 0)

    def test_final_send_and_receiver_are_independently_revocable(self):
        sent = []
        first = self.start("first", "goal_reviewer", ["investigate"])
        dispatch_cli.submit(self.ctx(), first, lambda row, text: sent.append(text))
        self.assertEqual(sent, [first["payload"]])
        with self.assertRaises(GTError):
            dispatch_cli.submit(self.ctx(), first, lambda *_: sent.append("duplicate"))
        second = self.start("second", "goal_reviewer", ["investigate"])
        dispatch_cli.amend(self.ctx(), {"deny": ["investigate"], "reason": "withdrawn"})
        with self.assertRaises(GTError):
            dispatch_cli.submit(self.ctx(), second, lambda *_: sent.append("revoked"))
        with self.assertRaises(GTError):
            self.record(first, "accepted")
        self.assertEqual(len(sent), 1)
        self.assertEqual(self.state().dispatches[second["id"]]["state"], "claimed")

    def test_deadline_is_closed_on_equality(self):
        with patch.dict(os.environ, GT_NOW="2026-10-18T08:00:00Z"):
            row = self.start(deadline_at="2026-10-18T08:00:01Z")
        with patch.dict(os.environ, GT_NOW="2026-10-18T08:00:01Z"):
            with self.assertRaises(GTError):
                self.record(row, "accepted")
            self.record(row, "unsent", trusted=True, revoked=True, evidence="verified no submission")

    def test_data_declared_as_host_proof_has_no_force(self):
        self.repo.ok("run", "T1", "--kind", "affected", "--", sys.executable, "-c", "pass")
        self.repo.ok("task", "done", "T1")
        dispatch_cli.amend(self.ctx(), {"task": "T1", "reason": "operator", "constraints": [
            {"action": "review", "model": "R", "requires_actual": True}]})
        request = dict(key="strict", host="codex", task="T1", member="goal_reviewer", actions=["review"])
        row = dispatch_cli.start(self.ctx(), request, host_facts={"readback": True})
        self.record(row, "returned")
        observation = dict(model="R", evidence="version-and-time", interval="full", source="host", complete=True)
        self.record(row, "observation", **observation)
        with self.assertRaises(GTError):
            self.approve(row)
        self.record(row, "observation", trusted=True, **dict(observation, interval="partial"))
        with self.assertRaises(GTError):
            self.approve(row)
        self.record(row, "observation", trusted=True, **observation)
        self.approve(row)
        self.assertFalse(dispatch.problems(self.state()))
        self.record(row, "observation", trusted=True, **dict(observation, model="Y", interval="mid"))
        self.assertTrue(dispatch.problems(self.state()))

    def test_archived_disputed_review_blocks_release_not_unrelated_goal(self):
        row = self.prepare_review()
        self.approve(row)
        project = self.ctx().project
        project.append("goal.finished", {"outcome": "achieved"}, "lead")
        project.append("goal", {"id": "G2", "title": "unrelated", "mode": "tracked", "done": []}, "lead")
        self.record(row, "dispute", trusted=True, source="host", interval="full", evidence="late error")
        self.assertFalse(self.state().dispatches)
        self.assertFalse(dispatch.problems(self.state()))
        self.assertTrue(dispatch.problems(self.state(), release=True))
        with self.assertRaises(GTError):
            self.record(row, "accepted")

    def test_run_binds_actor_and_context(self):
        row = self.start(actions=["affected"])
        self.record(row, "accepted")

        def run_as(member):
            ctx = self.ctx(dispatch=row["id"], as_=member)
            return evidence._run(ctx, ctx.active_goal_required(), "T1", "affected", None,
                                 [sys.executable, "-c", "pass"], None, self.repo.path, [])
        with self.assertRaises(GTError):
            run_as("goal_reviewer")
        run_as("goal_backend")
        state = self.state()
        receipt = next(iter(state.receipts.values()))
        self.assertEqual(receipt["dispatch"], row["id"])
        self.assertEqual(receipt["instance"], "instance-A")
        self.assertEqual(state.run_starts[receipt["started"]]["graph_context"], row["context"])
        with self.assertRaises(GTError):
            run_as("goal_backend")

    def test_crash_after_event_does_not_regrant_or_downgrade(self):
        from goalteams import ledger
        project = self.ctx().project
        old = project.read_lines()
        self.assertNotIn("managed_dispatch", project.manifest()["required_capabilities"])
        with patch.object(ledger.Project, "_write_head", side_effect=OSError("crash before head")):
            with self.assertRaises(OSError):
                self.start()
        self.assertIn("managed_dispatch", project.manifest()["required_capabilities"])
        self.assertEqual(project.read_lines()[:-1], old)
        with patch.object(ledger, "READER_CAPABILITIES", {"bound_delivery"}):
            with self.assertRaises(GTError):
                project.check_manifest()
            with self.assertRaises(GTError):
                project.append("report", {}, "lead")
        result = self.start()
        self.assertFalse(result["granted"])
        self.assertEqual(len(self.state().dispatches), 1)
        self.assertFalse(project.journal_path.exists())

    def test_legacy_operation_can_run_under_active_managed_session(self):
        self.session("claim")
        env = dict(GT_SESSION_EPOCH="1", GT_SESSION_HOLDER="operator")
        self.repo.ok("auth", "grant", "--actions", "push", "--scope", "local", env=env)
        self.repo.ok("operation", "prepare", "--action", "push", "--target", "test sink", env=env)
        op = next(iter(self.state().operations))
        self.repo.ok("operation", "dispatch", op, "--", sys.executable, "-c", "pass", env=env)
        self.assertEqual(self.state().operations[op]["state"], "executed")
        with self.assertRaises(GTError):
            operations.cmd_withdraw(self.ctx(operation=op, reason="late"))

    def test_unknown_cannot_unlock_write_with_self_report(self):
        row = self.start()
        self.record(row, "unknown")
        for kind in ("returned", "accepted", "blocked", "failed"):
            with self.assertRaises(GTError):
                self.record(row, kind, reason="some indication")
        self.assertEqual(self.state().dispatches[row["id"]]["state"], "unknown")
        self.record(row, "returned", trusted=True, evidence="host returned")
        self.assertEqual(self.state().dispatches[row["id"]]["state"], "returned")

    def test_unsettled_batch_blocks_session(self):
        self.ctx().project.append("loop.reserve", {"epoch": 1, "round": 1}, "lead")
        with self.assertRaises(GTError):
            self.session("claim")

    def test_loaded_rule_rollback_blocks_pending_send_and_receipt(self):
        path = "rules/date.json"  # outside the task scope
        self.repo.write(path, '{"version": 1}')
        self.repo.ok("context", "add", "rule", "date-v1", "--link", path)
        sent = []
        first = self.start("first", "goal_reviewer", ["investigate"])
        waiting = self.start("waiting", "goal_reviewer", ["investigate"])
        dispatch_cli.submit(self.ctx(), first, lambda row, _: sent.append(row["id"]))
        self.repo.write(path, '{"version": 0}')
        self.repo.ok("context", "add", "rule", "date-v0", "--link", path)
        with self.assertRaises(GTError):
            self.record(first, "accepted")
        with self.assertRaises(GTError):
            dispatch_cli.submit(self.ctx(), waiting, lambda row, _: sent.append(row["id"]))
        self.assertEqual(sent, [first["id"]])
        fresh = self.start("fresh", "goal_reviewer", ["investigate"])
        dispatch_cli.submit(self.ctx(), fresh, lambda row, _: sent.append(row["id"]))
        self.assertEqual(sent, [first["id"], fresh["id"]])

    def test_rule_revision_ignores_duplicate_versions_and_unrelated_context(self):
        def stamps():
            return [dispatch._review_stamp(self.ctx(), self.state(), task) for task in ("T1", "@goal")]

        original = stamps()
        self.repo.ok("context", "add", "knowledge", "date-v1")
        self.repo.ok("context", "add", "tool", "clock")
        self.assertEqual(stamps(), original)
        self.repo.ok("context", "add", "rule", "date-v1", "--link", "README.md")
        v1 = stamps()
        self.assertTrue(all(a != b for a, b in zip(original, v1)))
        self.repo.ok("context", "add", "rule", "other-v1", "--link", "src/calc.py")
        before = stamps()
        row = self.start()
        self.repo.ok("context", "add", "rule", "date-v1", "--link", "README.md")
        self.repo.ok("context", "add", "tool", "other")
        self.assertEqual(stamps(), before)
        self.record(row, "accepted")
        self.repo.ok("context", "add", "rule", "date-v0", "--link", "README.md")
        self.repo.ok("context", "add", "rule", "date-v1", "--link", "README.md")
        self.assertTrue(all(a != b for a, b in zip(stamps(), before)))
        with self.assertRaises(GTError):
            dispatch.bind(self.ctx(), self.state(), row["id"], "T1", "implement")

    def test_accepted_writer_rechecks_rule_before_action(self):
        self.repo.ok("context", "add", "rule", "date-v1", "--link", "README.md")
        row = self.start()
        self.record(row, "accepted")
        dispatch.bind(self.ctx(), self.state(), row["id"], "T1", "implement")
        self.repo.ok("context", "add", "rule", "date-v0", "--link", "README.md")
        with self.assertRaises(GTError):
            dispatch.bind(self.ctx(), self.state(), row["id"], "T1", "implement")

    def test_claim_cannot_be_submitted_after_candidate_changes(self):
        row = self.start()
        self.repo.write("src/calc.py", "def add(a, b): return 0")
        with self.assertRaisesRegex(GTError, "快照"):
            self.start()
        with self.assertRaisesRegex(GTError, "快照"):
            dispatch_cli.submit(self.ctx(), row, lambda *_: self.fail("outdated packet was sent"))

    def test_two_adverse_facts_require_two_clarifications(self):
        dispatch_cli.amend(self.ctx(), {"reason": "all reviews", "constraints": [
            {"action": "review", "model": "review-A"}]})
        self.assertTrue(dispatch.problems(self.state(), "T1"))
        row = self.prepare_review()
        self.assertEqual(row["requested"], "review-A")
        self.approve(row)
        self.assertFalse(dispatch.problems(self.state()))
        proof = dict(source="host", interval="full", trusted=True)
        first = self.record(row, "dispute", evidence="identity", **proof)
        second = self.record(row, "dispute", evidence="unauthorized", **proof)
        self.assertEqual(len(second["disputes"]), 2)
        remaining = self.record(row, "resolve", evidence="reviewer verified", addresses=first["disputed"], **proof)
        self.assertTrue(dispatch.problems(self.state()))
        self.record(row, "resolve", evidence="authorized", addresses=remaining["disputed"], **proof)
        self.assertFalse(dispatch.problems(self.state()))

    def test_pause_is_not_a_withdrawal(self):
        self.repo.ok("auth", "grant", "--actions", "push", "--scope", "local")
        self.repo.ok("operation", "prepare", "--action", "push", "--target", "test sink")
        op = next(iter(self.state().operations))
        dispatch_cli.amend(self.ctx(), {"pause": True, "reason": "review authorization"})
        with self.assertRaises(GTError):
            operations.cmd_withdraw(self.ctx(operation=op, reason="paused"))
        self.assertEqual(self.state().operations[op]["state"], "prepared")

    def test_impossible_limits_never_enter_the_ledger(self):
        initial = self.repo.events()
        for value in ("NaN", "inf", "1e300"):
            with self.subTest(value=value):
                result = self.repo.gt("control", "set", "--minutes", value)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(initial, self.repo.events())

    def test_transitive_counterevidence_stops_before_send(self):
        source = self.start("a", "goal_reviewer", ["investigate"])
        self.record(source, "returned", "a")
        middle = self.start("b", "goal_sqa", ["investigate"], upstream=[source["id"]])
        self.record(middle, "returned", "b")
        claim = self.start("c", upstream=[middle["id"]])
        self.record(source, "dispute", "a", trusted=True, evidence="changed", source="host", interval="full")
        sent = []
        with self.assertRaises(GTError):
            dispatch_cli.submit(self.ctx(), claim, lambda *args: sent.append(True))
        self.assertFalse(sent)
        with self.assertRaises(GTError):
            self.record(claim, "accepted", "c")
        self.record(claim, "returned", "c")
        self.assertTrue(dispatch.problems(self.state(), "T1"))
        with self.assertRaises(GTError):
            self.start("d", upstream=[middle["id"]])

    def test_pilot_new_key_is_not_a_new_retry_budget(self):
        dispatch_cli.amend(self.ctx(), {"pilot": True, "reason": "budget"})
        row = self.start("first")
        for step in ("first", "second"):
            if step == "second":
                row = self.start("second", retry_of=row["id"])
            self.record(row, "accepted", step)
            self.record(row, "failed", step, reason=step)
        with self.assertRaises(GTError):
            self.start("third")


    def test_mandatory_work_cannot_be_replaced_by_an_unrelated_check(self):
        dispatch_cli.amend(self.ctx(), {"task": "T1", "reason": "must use", "constraints": [
            {"action": "implement", "member": "goal_backend", "require_member": True}]})
        self.assertTrue(dispatch.problems(self.state(), "T1"))
        self.repo.ok("run", "T1", "--kind", "affected", "--", sys.executable, "-c", "pass")
        self.assertTrue(dispatch.problems(self.state()))
        original = self.start()
        self.record(original, "returned")
        self.assertFalse(dispatch.problems(self.state(), "T1"))
