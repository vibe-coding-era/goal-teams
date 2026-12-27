"""DAG coverage and operation-dispatch gates, using only a temp fixture marker."""
from __future__ import annotations

import json
import shlex
import unittest

from tests.test_gt import HAS_GIT
from tests import test_release_stages as fixtures
from tests.test_release_stages import row, staged, READBACK, PYTHON


@unittest.skipUnless(HAS_GIT, "git required")
class StageAdmissionTests(unittest.TestCase):
    make = fixtures.ReleaseStageTests.make
    apply = fixtures.ReleaseStageTests.apply
    accepted = fixtures.ReleaseStageTests.accepted
    check = fixtures.ReleaseStageTests.check
    prepared = fixtures.ReleaseStageTests.prepared

    def test_dag_predecessor_coverage_requires_all_pre_tasks(self):
        repo = self.make()
        rows = staged() + [row("B2", scope="README.md")]
        result = self.apply(repo, rows)
        self.assertNotEqual(result.returncode, 0, "R2 left an independent prepublish task outside dependency closure")
        # Passing transitive coverage: B2 depends on F1, R2 depends on B2.
        rows[1]["deps"] = ["B2"]
        rows[-1]["deps"] = ["F1"]
        self.assertEqual(self.apply(repo, rows).returncode, 0)
        self.accepted(repo, "F1")
        self.assertNotEqual(repo.gt("task", "start", "R2").returncode, 0)
        self.accepted(repo, "B2")
        self.assertEqual(repo.gt("task", "start", "R2").returncode, 0)

    def intent(self, repo):
        repo.ok("auth", "grant", "--actions", "release", "--scope", "fixture only")
        return json.loads(repo.ok("--json", "operation", "prepare", "--action", "release", "--target", "isolated fixture release",
                                  "--readback", shlex.join([PYTHON, "-c", "from pathlib import Path; assert Path('.goal-teams/released').is_file()"]),
                                  "--required"))["id"]

    def test_actual_dispatch_checks_gate_and_uses_once_semantics(self):
        marker = [PYTHON, "-c", "from pathlib import Path; Path('.goal-teams/released').write_text('once')"]
        repo = self.make()
        self.assertEqual(self.apply(repo, staged()).returncode, 0)
        op = self.intent(repo)
        refused = repo.gt("operation", "dispatch", op, "--", *marker)
        self.assertNotEqual(refused.returncode, 0, "staged release dispatch ran before prepublish was ready")
        self.assertFalse((repo.path / ".goal-teams/released").exists())
        self.assertEqual(json.loads(repo.ok("--json", "operation", "list"))[0]["state"], "prepared")
        repo = self.make()
        self.prepared(repo, staged())
        self.assertEqual(self.check(repo, "--release")[0], 0)
        op = self.intent(repo)
        repo.ok("operation", "dispatch", op, "--", *marker)
        repo.ok("operation", "confirm", op)
        self.assertTrue((repo.path / ".goal-teams/released").is_file())
        self.assertNotEqual(repo.gt("operation", "dispatch", op, "--", *marker).returncode, 0)
        self.assertNotEqual(self.check(repo, "--release")[0], 0)

    def test_receipt_without_operation_is_explicitly_not_ready(self):
        repo = self.make()
        self.prepared(repo, staged())
        repo.ok("run", "-", "--kind", "release", "--", *READBACK)
        code, result = self.check(repo, "--release")
        self.assertNotEqual(code, 0)
        self.assertEqual(result["gates"]["operations"], "failed")


if __name__ == "__main__":
    unittest.main()
