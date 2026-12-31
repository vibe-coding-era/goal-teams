"""Q25/Q27. Only in-process adapters may assert an isolated read snapshot."""
from concurrent.futures import ThreadPoolExecutor
import sys
import unittest

from tests import test_delivery_dispatch_contract as contract
from tests.test_gt import Repo, medium_goal
from goalteams import dispatch_cli
from goalteams.util import GTError


class Reserve(unittest.TestCase):
    ctx = contract.Managed.ctx
    start = contract.Managed.start
    state = contract.Managed.state
    record = contract.Managed.record
    approve = contract.Managed.approve

    def prepare(self, *, two=False, tdd=False):
        self.repo = Repo(git=False)
        self.addCleanup(self.repo.close)
        medium_goal(self.repo, tdd=tdd)
        if two:
            self.repo.ok("task", "add", "T2", "other", "--owner", "goal_backend",
                         "--validator", "goal_reviewer", "--scope", "src/extra.py",
                         "--accept", "ok", "--exit", "ok", *(["--tdd"] if tdd else []))
        self.repo.ok("plan", "apply")

    def read(self, key, digest=None, **kwargs):
        return dispatch_cli.start(self.ctx(), dict(key=key, task="T1", host="codex",
                                  member="goal_reviewer", actions=["investigate"], **kwargs),
                                  host_facts={"immutable_snapshot": digest} if digest else None)

    def test_only_attested_snapshot_can_overlap_writer(self):
        self.prepare(two=True)
        writer = self.start(resources=["DB", "port:4321"])
        with self.assertRaises(GTError):
            self.start("independent-dir", task="T2")
        with self.assertRaises(GTError):
            self.read("local")
        with self.assertRaises(GTError):
            self.read("fake", immutable_snapshot="a" * 64)
        with self.assertRaises(GTError):
            self.read("bad", "invalid")
        frozen = self.read("frozen", "a" * 64)
        self.assertEqual(frozen["immutable_snapshot"], "a" * 64)
        for token in ("db", "PORT:4321", "unknown"):
            with self.assertRaises(GTError):
                self.read(token, "a" * 64, resources=[token])
        self.record(writer, "returned")
        another = self.start("again", task="T2")
        self.record(another, "returned")
        self.read("local")
        with self.assertRaises(GTError):
            self.start("new-writer")

    def test_mutable_aliases_are_never_assumed_distinct(self):
        self.prepare()
        self.repo.write("src/data", "hi")
        real = self.repo.path / "src" / "data"
        link = self.repo.path / "alias"
        try:
            link.symlink_to(real)
        except OSError:
            self.skipTest("OS disallows symlinks")
        self.read("db", resources=[str(real)])
        for token in (str(real).upper(), str(link), "unknown"):
            with self.assertRaises(GTError):
                self.read("other", resources=[token])
        self.assertEqual(real.read_text(), "hi")

    def test_pilot_denies_nine_step_split_before_first_claim(self):
        self.prepare(two=True, tdd=True)
        rules = [dict(action=x, model=x) for x in ("red", "implement", "green")]
        rules.append(dict(action="audit", member="goal_completion_auditor", require_member=True))
        dispatch_cli.amend(self.ctx(), dict(reason="allocation D", pilot=True, constraints=rules))
        with self.assertRaisesRegex(GTError, "试点"):
            self.start(actions=["red"])
        self.assertEqual(self.state().dispatches, {})
        self.assertTrue(self.state().dispatch_constraints["@goal"]["pilot"])
        dispatch_cli.amend(self.ctx(), dict(reason="D fallback", pilot=False))
        self.assertTrue(self.start(actions=["red"])["granted"])

    def test_cross_host_steps_reserve_separate_submissions(self):
        self.prepare(tdd=True)
        dispatch_cli.amend(self.ctx(), dict(reason="split", pilot=True, constraints=[
            dict(action="red", host="codex"), dict(action="implement", host="claude"),
            dict(action="green", host="codex")]))
        request = dict(task="T1", actions=["red"], host="codex")
        self.assertEqual(dispatch_cli._pilot_remaining(self.state(), [], request), (2, 1))
        self.assertTrue(self.start(actions=["red"])["granted"])

    def test_five_submissions_include_two_reviews_and_audit(self):
        self.prepare(two=True)
        dispatch_cli.amend(self.ctx(), dict(reason="allocated", pilot=True, constraints=[
            dict(action="implement", member="goal_backend", require_member=True),
            dict(action="audit", member="goal_completion_auditor", require_member=True)]))
        for task in ("T1", "T2"):
            row = self.start("work" + task, task=task)
            self.record(row, "returned", "worker-" + task)
            self.repo.ok("run", task, "--kind", "affected", "--", sys.executable, "-c", "pass")
            self.repo.ok("task", "done", task)
            row = self.start("review" + task, "goal_reviewer", ["review"], task)
            self.record(row, "returned", "reviewer-" + task)
            self.approve(row)
        row = self.start("audit", "goal_completion_auditor", ["audit"], "@goal")
        self.record(row, "returned", "auditor")
        self.approve(row)
        summary = dispatch_cli.status(self.ctx(id=None))
        self.assertEqual(summary["used"], 5)
        self.assertFalse(summary["problems"])

    def test_hard_audit_remains_reserved_after_last_task_is_approved(self):
        self.prepare()
        dispatch_cli.amend(self.ctx(), dict(reason="hard audit", pilot=True, constraints=[
            dict(action="audit", member="goal_completion_auditor", require_member=True)]))
        self.repo.ok("run", "T1", "--kind", "affected", "--", sys.executable, "-c", "pass")
        self.repo.ok("task", "done", "T1")
        row = self.start("review", "goal_reviewer", ["review"])
        self.record(row, "returned")
        self.approve(row)
        for i in range(6):
            self.record(self.read(str(i)), "rejected", None)
        with self.assertRaisesRegex(GTError, "试点"):
            self.read("would-spend-audit")
        self.assertTrue(self.start("audit", "goal_completion_auditor", ["audit"], "@goal")["granted"])

    def test_contested_third_slot_and_last_unreserved_submission(self):
        self.prepare()
        dispatch_cli.amend(self.ctx(), dict(reason="opt in", pilot=True))

        def try_read(key):
            try:
                return self.read(key)
            except GTError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = [self.read("a"), self.read("b")]
            winners = list(filter(None, pool.map(try_read, ("c", "d"))))
            self.assertEqual(len(winners), 1)
            for row in first + winners:
                self.record(row, "rejected", None)
            for i in range(3):
                self.record(self.read("extra%d" % i), "rejected", None)
            self.assertEqual(sum(bool(r) for r in pool.map(try_read, ("e", "f"))), 1)
        self.assertEqual(len(self.state().dispatches), 7)

    def test_ordinary_delegation_has_no_pilot_cap(self):
        self.prepare()
        for i in range(9):
            self.record(self.read(str(i)), "rejected", None)
        self.assertEqual(len(self.state().dispatches), 9)
