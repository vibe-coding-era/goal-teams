"""An existing grant never outranks a later operator instruction (Q29)."""
import json
import sys
import unittest

from tests.test_gt import HAS_GIT, Repo, medium_goal
from goalteams.ledger import Project
from goalteams.state import reduce


@unittest.skipUnless(HAS_GIT, "git required")
class RevocationTests(unittest.TestCase):
    def test_prepared_push_is_not_sent_after_revocation(self):
        repo = Repo()
        self.addCleanup(repo.close)
        medium_goal(repo, tdd=False)
        repo.ok("auth", "grant", "--actions", "push", "--scope", "test receiver only")
        args = ("--json", "operation", "prepare", "--action", "push", "--target", "test receiver")
        command = (sys.executable, "-c", "from pathlib import Path; Path('accepted').touch()")
        positive = json.loads(repo.ok(*args))["id"]
        repo.ok("operation", "dispatch", positive, "--", *command)
        marker = repo.path / "accepted"
        self.assertTrue(marker.exists())
        repo.ok("operation", "confirm", positive, "--", sys.executable, "-c", "pass")
        marker.unlink()
        pending = json.loads(repo.ok(*args))["id"]
        project = Project(repo.path)
        state = reduce(project.events())
        project.append("dispatch.constraint", {"task": "@goal", "deny": ["push"],
                       "reason": "operator paused push", "goal_seq": state.goal_seq}, "lead")
        blocked = repo.gt("operation", "dispatch", pending, "--", *command)
        self.assertFalse(marker.exists(), "revoked push reached receiver")
        self.assertEqual(blocked.returncode, 3, blocked.stderr)
        self.assertEqual(reduce(project.events()).operations[pending]["state"], "prepared")
