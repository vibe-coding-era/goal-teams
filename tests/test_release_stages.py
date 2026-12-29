"""CLI regressions for the release prerequisite/readback deadlock.

All publication and installation receipts here are isolated fixture commands.
They prove the gate protocol, never an actual remote release or host install.
"""
from __future__ import annotations

import json
import shlex
import sys
import unittest

from tests.test_gt import HAS_GIT, Repo, UNITTEST, settle

PYTHON = sys.executable
BUILD = [PYTHON, "-c", "from pathlib import Path; p=Path('dist/a'); p.parent.mkdir(exist_ok=True); p.write_text('candidate')"]
READBACK = [PYTHON, "-c", "from pathlib import Path; assert Path('dist/a').read_text()=='candidate'"]
INSTALL = [PYTHON, "-c", "from pathlib import Path; assert Path('dist/a').read_text()=='candidate'; print('fixture install readback')"]


def row(task_id, *, stage=None, deps=(), kind="ops", scope="src/calc.py"):
    data = dict(id=task_id, title=task_id, owner="goal_release_engineer", validator="goal_reviewer",
                kind=kind, tdd=False, scopes=[scope], deps=list(deps), accept="observed evidence",
                exit="independent review and command evidence",
                exit_condition={"required_receipt_types": ["review"] if kind == "review" else ["evidence", "review"],
                                "on_budget_exhaustion": "blocked"})
    if stage is not None:
        data["release_stage"] = stage
    return data


def staged():
    return [row("F1"), row("R2", stage="release_readback", deps=["F1"], scope="reports/**"),
            row("I2", stage="install_readback", deps=["R2"], scope="reports/**"),
            row("V2", stage="postpublish_audit", deps=["R2", "I2"], kind="review", scope="reports/**")]


@unittest.skipUnless(HAS_GIT, "git required")
class ReleaseStageTests(unittest.TestCase):
    def make(self):
        repo = Repo()
        self.addCleanup(repo.close)
        repo.ok("init")
        repo.ok("goal", "stage-aware release", "--mode", "tracked", "--impact", "config_change",
                "--release", "--done", "fixture tests pass", "--check", shlex.join(UNITTEST))
        return repo

    def apply(self, repo, rows):
        repo.write(".goal-teams/staged-plan.json", json.dumps({"tasks": rows}))
        return repo.gt("plan", "apply", ".goal-teams/staged-plan.json")

    def accepted(self, repo, task, kind="affected", command=UNITTEST):
        repo.ok("run", task, "--kind", kind, "--", *command)
        repo.ok("task", "done", task)
        repo.ok("review", task, "--by", "goal_reviewer", "--verdict", "pass", "--note", "fixture check")

    def prepared(self, repo, rows):
        p = self.apply(repo, rows)
        self.assertEqual(p.returncode, 0, "stage-aware prepublish plan rejected: " + p.stdout + p.stderr)
        self.accepted(repo, "F1")
        settle(repo)
        repo.ok("run", "-", "--kind", "regression", "--", *UNITTEST)
        repo.ok("review", "@goal", "--by", "goal_security", "--verdict", "pass", "--note", "fixture security")
        repo.ok("run", "-", "--kind", "build", "--artifact", "dist/a", "--", *BUILD)

    def check(self, repo, *args):
        p = repo.gt("--json", "check", *args)
        return p.returncode, json.loads(p.stdout)

    def test_real_cli_preparation_passes_but_finish_waits_for_all_postpublish_steps(self):
        repo = self.make()
        self.prepared(repo, staged())
        rc, result = self.check(repo, "--release")
        self.assertEqual(rc, 0, "stage-aware prepublish did not become ready: " + str(result["reasons"]))
        self.assertEqual(result["status"], "ready")
        self.assertFalse(result["goal_achieved"])
        self.assertEqual(repo.gt("finish").returncode, 1)
        self.accepted(repo, "R2", "release", READBACK)
        self.assertEqual(repo.gt("finish").returncode, 1)
        self.accepted(repo, "I2", "install", INSTALL)
        self.assertEqual(repo.gt("finish").returncode, 1)
        repo.ok("task", "done", "V2")
        repo.ok("review", "V2", "--by", "goal_reviewer", "--verdict", "pass", "--note", "fixture final audit")
        self.assertEqual(repo.gt("finish").returncode, 0)
        self.assertTrue(any(e["type"] == "goal.finished" for e in repo.events()))

    def test_legacy_unspecified_pending_task_still_blocks(self):
        repo = self.make()
        self.prepared(repo, [row("F1"), row("R2", deps=["F1"], scope="reports/**")])
        rc, result = self.check(repo, "--release")
        self.assertEqual(rc, 1)
        self.assertTrue(any("R2" in reason for reason in result["reasons"]))

    def test_forbidden_stage_routes_and_relabel(self):
        for label, rows in (
            ("code", [row("F1"), row("P", stage="release_readback", deps=["F1"], kind="code")]),
            ("reverse", [row("F1", deps=["R2"]), row("R2", stage="release_readback")]),
            ("install_without_release", [row("F1"), row("I2", stage="install_readback", deps=["F1"])]),
            ("unknown", [row("F1"), row("X", stage="other", deps=["F1"])]),
        ):
            with self.subTest(label=label):
                repo = self.make()
                self.assertNotEqual(self.apply(repo, rows).returncode, 0)
        repo = self.make()
        self.assertEqual(self.apply(repo, [row("F1"), row("R2", deps=["F1"])]).returncode, 0)
        self.assertNotEqual(self.apply(repo, [row("F1"), row("R2", stage="release_readback", deps=["F1"])]).returncode, 0)

    def test_failed_postpublish_command_and_build_drift_block_readiness(self):
        repo = self.make()
        self.prepared(repo, staged())
        failed = repo.gt("run", "R2", "--kind", "release", "--", PYTHON, "-c", "raise SystemExit(7)")
        self.assertNotEqual(failed.returncode, 0)
        self.assertNotEqual(self.check(repo, "--release")[0], 0)
        repo = self.make()
        self.prepared(repo, staged())
        repo.write("dist/a", "wrong")
        self.assertNotEqual(self.check(repo, "--release")[0], 0)

    def test_generic_affected_cannot_substitute_for_release_and_install(self):
        repo = self.make()
        self.prepared(repo, staged())
        for task in ("R2", "I2"):
            self.accepted(repo, task)
            self.assertNotEqual(repo.gt("finish").returncode, 0)
            # Correct receipt is needed before the dependent stage can proceed.
            repo.ok("run", task, "--kind", "release" if task == "R2" else "install", "--", *(READBACK if task == "R2" else INSTALL))
            repo.ok("review", task, "--by", "goal_reviewer", "--verdict", "pass", "--note", "fixture fresh staged receipt")


if __name__ == "__main__":
    unittest.main()
