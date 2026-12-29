"""The install side-effect gate uses actual CLI fixture receipts, not a real installation."""
from __future__ import annotations

import json
import shlex
import unittest

from tests.test_gt import HAS_GIT
from tests import test_release_stages as fixtures
from tests.test_release_stages import staged, READBACK, PYTHON


@unittest.skipUnless(HAS_GIT, "git required")
class InstallAdmissionTests(unittest.TestCase):
    make = fixtures.ReleaseStageTests.make
    apply = fixtures.ReleaseStageTests.apply
    accepted = fixtures.ReleaseStageTests.accepted
    prepared = fixtures.ReleaseStageTests.prepared

    def intent(self, repo):
        repo.ok("auth", "grant", "--actions", "install", "--scope", "isolated fixture only")
        return json.loads(repo.ok("--json", "operation", "prepare", "--action", "install", "--target", "isolated fixture installation",
                                  "--readback", shlex.join([PYTHON, "-c", "from pathlib import Path; assert Path('.goal-teams/installed').is_file()"]),
                                  "--required"))["id"]

    def test_staged_install_requires_reviewed_release_receipt_and_once_intent(self):
        marker = [PYTHON, "-c", "from pathlib import Path; Path('.goal-teams/installed').write_text('once')"]
        repo = self.make()
        self.prepared(repo, staged())
        op = self.intent(repo)
        refused = repo.gt("operation", "dispatch", op, "--", *marker)
        self.assertNotEqual(refused.returncode, 0, "install dispatch ran before reviewed release readback")
        self.assertFalse((repo.path / ".goal-teams/installed").exists())
        self.accepted(repo, "R2", "release", READBACK)
        repo.ok("operation", "dispatch", op, "--", *marker)
        repo.ok("operation", "confirm", op)
        self.assertTrue((repo.path / ".goal-teams/installed").is_file())
        self.assertNotEqual(repo.gt("operation", "dispatch", op, "--", *marker).returncode, 0)
        op2 = self.intent(repo)
        self.assertNotEqual(repo.gt("operation", "dispatch", op2, "--", *marker).returncode, 0)

    def test_no_install_stage_refuses_install_operation(self):
        repo = self.make()
        rows = staged()
        rows.pop(2)
        rows[-1]["deps"] = ["R2"]
        self.prepared(repo, rows)
        self.accepted(repo, "R2", "release", READBACK)
        op = self.intent(repo)
        marker = [PYTHON, "-c", "from pathlib import Path; Path('.goal-teams/installed').write_text('once')"]
        self.assertNotEqual(repo.gt("operation", "dispatch", op, "--", *marker).returncode, 0)
        self.assertFalse((repo.path / ".goal-teams/installed").exists())

    def test_stale_or_unknown_release_refuses_install_dispatch(self):
        marker = [PYTHON, "-c", "from pathlib import Path; Path('.goal-teams/installed').write_text('once')"]
        repo = self.make()
        self.prepared(repo, staged())
        self.accepted(repo, "R2", "release", READBACK)
        repo.write("dist/a", "tampered")
        op = self.intent(repo)
        self.assertNotEqual(repo.gt("operation", "dispatch", op, "--", *marker).returncode, 0)
        self.assertFalse((repo.path / ".goal-teams/installed").exists())
        repo = self.make()
        self.prepared(repo, staged())
        repo.ok("auth", "grant", "--actions", "release", "--scope", "isolated fixture only")
        rel = json.loads(repo.ok("--json", "operation", "prepare", "--action", "release", "--target", "isolated fixture release"))["id"]
        self.assertNotEqual(repo.gt("operation", "dispatch", rel, "--", PYTHON, "-c", "raise SystemExit(7)").returncode, 0)
        self.accepted(repo, "R2", "release", READBACK)
        op = self.intent(repo)
        self.assertNotEqual(repo.gt("operation", "dispatch", op, "--", *marker).returncode, 0)
        self.assertFalse((repo.path / ".goal-teams/installed").exists())


if __name__ == "__main__":
    unittest.main()
