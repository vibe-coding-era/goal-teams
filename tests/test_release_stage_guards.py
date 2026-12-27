"""Stage guard negative controls; no real external writes or host installation."""
from __future__ import annotations

import json
import shlex
import unittest

from tests.test_gt import HAS_GIT, UNITTEST
from tests import test_release_stages as fixtures
from tests.test_release_stages import row, staged, READBACK, PYTHON


@unittest.skipUnless(HAS_GIT, "git required")
class StageGuardTests(unittest.TestCase):
    # Reuse the setup helpers without subclassing the original test cases.
    make = fixtures.ReleaseStageTests.make
    apply = fixtures.ReleaseStageTests.apply
    accepted = fixtures.ReleaseStageTests.accepted
    check = fixtures.ReleaseStageTests.check
    prepared = fixtures.ReleaseStageTests.prepared

    def test_direct_edits_incomplete_and_cancelled_plan_rejected(self):
        repo = self.make()
        self.assertEqual(self.apply(repo, staged()).returncode, 0)
        before = repo.events()
        self.assertNotEqual(repo.gt("task", "edit", "F1", "--release-stage", "release_readback").returncode, 0)
        self.assertNotEqual(repo.gt("task", "edit", "R2", "--kind", "code").returncode, 0)
        self.assertNotEqual(repo.gt("task", "cancel", "F1", "--reason", "hide").returncode, 0)
        self.assertNotEqual(repo.gt("task", "cancel", "I2", "--reason", "hide").returncode, 0)
        self.assertEqual(repo.events(), before)
        repo = self.make()
        self.assertNotEqual(self.apply(repo, staged()[:-1]).returncode, 0, "missing final audit")
        repo = self.make()
        self.assertEqual(self.apply(repo, [row("F1"), row("OLD")]).returncode, 0)
        repo.ok("task", "cancel", "OLD", "--reason", "historical task")
        self.assertNotEqual(self.apply(repo, staged()).returncode, 0)

    def test_non_release_goal_cannot_defer_tasks(self):
        repo = self.make()
        # Isolated new development goal, not an update to the release phase.
        repo.ok("loop", "decide", "stop", "--outcome", "stopped", "--reason", "fixture")
        repo.ok("goal", "ordinary development", "--mode", "tracked", "--impact", "config_change")
        self.assertNotEqual(self.apply(repo, staged()).returncode, 0)

    def test_missing_pre_evidence_blocks_and_post_scope_cannot_cover_source(self):
        repo = self.make()
        self.assertEqual(self.apply(repo, staged()).returncode, 0)
        self.assertNotEqual(self.check(repo, "--release")[0], 0)
        repo = self.make()
        self.prepared(repo, staged())
        repo.write("reports/not-reviewed.txt", "new source-like content")
        code, result = self.check(repo, "--release")
        self.assertNotEqual(code, 0)
        self.assertTrue(any("前置任务范围" in r for r in result["reasons"]), result)

    def test_post_started_and_unknown_optional_operation_not_ready(self):
        repo = self.make()
        self.prepared(repo, staged())
        repo.ok("--as", "goal_release_engineer", "task", "start", "R2")
        self.assertNotEqual(self.check(repo, "--release")[0], 0)
        repo = self.make()
        self.prepared(repo, staged())
        repo.ok("auth", "grant", "--actions", "release", "--scope", "isolated fixture only")
        operation = json.loads(repo.ok("--json", "operation", "prepare", "--action", "release", "--target", "fixture sandbox release",
                                       "--readback", shlex.join(READBACK)))["id"]
        # The fixture's command deliberately reports unknown; never makes an external call.
        self.assertNotEqual(repo.gt("operation", "dispatch", operation, "--", PYTHON, "-c", "raise SystemExit(7)").returncode, 0)
        code, result = self.check(repo, "--release")
        self.assertNotEqual(code, 0)
        self.assertTrue(any("未对账" in r for r in result["reasons"]), result)
        self.assertNotEqual(repo.gt("operation", "dispatch", operation, "--", *READBACK).returncode, 0)

    def test_wrong_task_manual_and_wrong_order_do_not_satisfy_release(self):
        repo = self.make()
        self.prepared(repo, staged())
        self.assertNotEqual(repo.gt("run", "I2", "--kind", "install", "--", *READBACK).returncode, 0)
        repo.ok("run", "-", "--kind", "release", "--", *READBACK)
        self.assertNotEqual(self.check(repo, "--release")[0], 0)
        self.accepted(repo, "R2")
        self.assertNotEqual(repo.gt("run", "I2", "--kind", "install", "--", *READBACK).returncode, 0)
        repo.ok("run", "R2", "--kind", "release", "--manual", "--result", "pass",
                "--note", "fixture claim", "--evidence", "dist/a")
        self.assertNotEqual(repo.gt("finish").returncode, 0)
        self.assertNotEqual(repo.gt("run", "I2", "--kind", "install", "--", *READBACK).returncode, 0)

    def test_latest_command_requires_later_review_and_final_audit(self):
        repo = self.make()
        self.prepared(repo, staged())
        self.accepted(repo, "R2", "release", READBACK)
        repo.ok("run", "R2", "--kind", "release", "--", *READBACK)
        self.assertNotEqual(repo.gt("run", "I2", "--kind", "install", "--", *READBACK).returncode, 0)
        self.assertNotEqual(repo.gt("finish").returncode, 0)


if __name__ == "__main__":
    unittest.main()
