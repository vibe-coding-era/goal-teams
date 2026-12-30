"""Q29: a later instruction wins even during command path resolution."""
import contextlib
import io
import json
import sys
import unittest
from argparse import Namespace
from unittest.mock import patch

from tests.test_gt import Repo, medium_goal
from goalteams import cli, dispatch_cli, runner
from goalteams.context import Ctx
from goalteams.state import reduce


class LaunchGate(unittest.TestCase):
    def setUp(self):
        self.repo = Repo(git=False)
        self.addCleanup(self.repo.close)
        medium_goal(self.repo, tdd=False)
        self.repo.ok("plan", "apply")

    def revoked_launch(self, action, *args):
        resolve = runner._resolve
        marker = self.repo.path / "unexpected"
        root = str(self.repo.path)

        def revoke(argv):
            dispatch_cli.amend(Ctx(Namespace(root=root)), {"reason": "stop now", "deny": [action]})
            return resolve(argv)

        with patch.object(runner, "_resolve", revoke), contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            status = cli.main(["--root", root, *args, "--", sys.executable, "-c",
                               "from pathlib import Path; Path(%r).touch()" % str(marker)])
        state = reduce(self.repo.events())
        self.assertIn(action, state.dispatch_constraints["@goal"]["deny"])
        self.assertFalse(marker.exists(), "revoked process ran")
        self.assertNotEqual(status, 0)
        return state

    def test_first_instruction_while_resolving_ordinary_run(self):
        state = self.revoked_launch("affected", "run", "T1", "--kind", "affected")
        self.assertFalse(state.running)
        receipt = next(e for e in self.repo.events() if e["type"] == "run")
        self.assertEqual(receipt["data"]["exit_code"], 126)

    def test_first_instruction_while_resolving_external_dispatch(self):
        self.repo.ok("auth", "grant", "--actions", "push", "--scope", "test receiver only")
        intent = self.repo.ok("--json", "operation", "prepare", "--action", "push", "--target", "test sink")
        ident = json.loads(intent)["id"]
        state = self.revoked_launch("push", "operation", "dispatch", ident)
        self.assertEqual(state.operations[ident]["state"], "unknown")
        self.assertEqual(state.operations[ident]["history"][-1]["exit_code"], 126)
