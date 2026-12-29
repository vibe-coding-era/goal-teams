"""A successful isolated installation operation is not final acceptance."""
import unittest

from tests import test_release_install_admission as fixtures
from tests.test_gt import HAS_GIT
from tests.test_release_stages import staged, READBACK, INSTALL, PYTHON


@unittest.skipUnless(HAS_GIT, "git required")
class InstallCompletionTests(unittest.TestCase):
    make = fixtures.InstallAdmissionTests.make
    prepared = fixtures.InstallAdmissionTests.prepared
    apply = fixtures.InstallAdmissionTests.apply
    accepted = fixtures.InstallAdmissionTests.accepted
    intent = fixtures.InstallAdmissionTests.intent

    def test_confirmed_install_operation_still_requires_i2_and_audit(self):
        repo = self.make()
        self.prepared(repo, staged())
        self.accepted(repo, "R2", "release", READBACK)
        op = self.intent(repo)
        repo.ok("operation", "dispatch", op, "--", PYTHON, "-c",
                "from pathlib import Path; Path('.goal-teams/installed').write_text('fixture')")
        repo.ok("operation", "confirm", op)
        self.assertNotEqual(repo.gt("finish").returncode, 0)
        self.accepted(repo, "I2", "install", INSTALL)
        self.assertNotEqual(repo.gt("finish").returncode, 0)
        repo.ok("task", "done", "V2")
        repo.ok("review", "V2", "--by", "goal_reviewer", "--verdict", "pass", "--note", "fixture final review")
        repo.ok("finish")
        self.assertTrue(any(e["type"] == "goal.finished" for e in repo.events()))


if __name__ == "__main__":
    unittest.main()
