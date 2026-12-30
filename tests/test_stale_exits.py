import json
import unittest

from tests.test_gt import Repo
from tests.test_v295_completion import snapshot, judge_snapshot


class ReviewExit(unittest.TestCase):
    def test_doc_review_lifecycle(self):
        for validator in ([], ["--validator", "goal_reviewer"]):
            with self.subTest(validator=validator):
                repo = Repo(git=False)
                self.addCleanup(repo.close)
                repo.ok("init")
                repo.ok("goal", "guide", "--impact", "config_change")
                repo.write("doc.md", "one")
                repo.ok("task", "add", "A", "guide", "--kind", "doc", "--scope", "doc.md",
                        "--accept", "complete", *validator)
                repo.ok("task", "done", "A")
                self.assertNotEqual(repo.gt("check").returncode, 0)
                review = ("review", "A", "--by", "goal_reviewer", "--verdict", "pass")
                repo.ok(*review)
                repo.ok("check")
                repo.write("doc.md", "two")
                check = json.loads(repo.gt("--json", "check").stdout)
                self.assertEqual(check["gates"]["review"], "stale", "stale review must remain mandatory")
                self.assertNotEqual(repo.gt("finish").returncode, 0)
                self.assertFalse(any(e["type"] == "goal.finished" for e in repo.events()))
                repo.ok(*review)
                repo.ok("finish")

    def test_axes_and_active_failures_are_not_interchangeable(self):
        snap = snapshot("config_change")
        self.assertTrue(judge_snapshot(snap).ok)
        snap.state.running[42] = {"kind": "affected", "cmd": ["check"]}
        result = judge_snapshot(snap)
        self.assertFalse(result.ok)
        self.assertEqual([result.axes[k] for k in ("runtime", "business", "release", "install")],
                         ["not_run"] * 4)
        snap.state.running.clear()
        snap.state.unknown_events.append({"type": "future"})
        self.assertFalse(judge_snapshot(snap).ok)

        from tests.test_release_stages import ReleaseStageTests, staged, PYTHON, READBACK
        from tests.test_release_install_admission import InstallAdmissionTests
        stages = ReleaseStageTests()
        self.addCleanup(stages.doCleanups)
        repo = stages.make()
        stages.prepared(repo, staged())
        repo.ok("auth", "grant", "--actions", "release", "--scope", "isolated fixture")
        op = json.loads(repo.ok("--json", "operation", "prepare", "--action", "release",
                                "--target", "isolated release"))["id"]
        self.assertNotEqual(repo.gt("operation", "dispatch", op, "--", PYTHON, "-c", "raise SystemExit(7)").returncode, 0)
        stages.accepted(repo, "R2", "release", READBACK)
        install = InstallAdmissionTests().intent(repo)
        marker = [PYTHON, "-c", "from pathlib import Path; Path('.goal-teams/installed').write_text('once')"]
        for status in ("unknown", "failed", "confirmed"):
            if status == "failed":
                self.assertNotEqual(repo.gt("operation", "reconcile", op, "--", PYTHON, "-c",
                                            "raise SystemExit(1)").returncode, 0)
            if status == "confirmed":
                repo.ok("operation", "reconcile", op, "--", *READBACK)
            with self.subTest(status=status):
                result = json.loads(repo.gt("--json", "check").stdout)
                self.assertFalse(result["ok"])
                if status != "confirmed":
                    self.assertNotEqual(repo.gt("operation", "dispatch", install, "--", *marker).returncode, 0)
                    self.assertFalse((repo.path / ".goal-teams/installed").exists())
                self.assertEqual(result["axes"]["release"] == "passed", status == "confirmed",
                                 "unconfirmed probe counted as release")
                self.assertEqual(result["gates"]["readback"] == "passed", status == "confirmed")
        repo.ok("operation", "dispatch", install, "--", *marker)
        self.assertTrue((repo.path / ".goal-teams/installed").exists())

    def test_optional_review_does_not_remove_explicit_exit(self):
        snap = snapshot("config_change")
        t = snap.state.tasks["T2"]
        t.kind, t.state, t.stale = "doc", "accepted", True
        t.reviews.append({"verdict": "pass", "by": "reviewer"})
        t.exit_condition = {"required_receipt_types": ["affected"], "on_budget_exhaustion": "replan"}
        receipt = snap.state.receipts.pop("R0")
        self.assertFalse(judge_snapshot(snap).ok, "missing affected exit")
        t.stale = False
        self.assertFalse(judge_snapshot(snap).ok)
        snap.state.receipts["R0"] = receipt
        self.assertTrue(judge_snapshot(snap).ok)

    def test_recovery_requires_new_start(self):
        snap = snapshot("config_change")
        snap.state.interrupted_runs.append({"started": 6, "seq": 8, "original": {
            "task": "T2", "kind": "affected", "cmd": ["test"]}})
        receipt = snap.state.receipts["R0"]
        receipt.update(started=5, seq=9, cmd=["test"])
        self.assertFalse(judge_snapshot(snap).ok)
        receipt.update(started=10, seq=11)
        self.assertTrue(judge_snapshot(snap).ok)
