"""Installed route lookup must not treat missing or oversized obligations as zero."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.test_gt import Repo, medium_goal
from goalteams import cli


class InstalledRoute(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.rules = self.base / "rules"
        self.rules.mkdir()
        self.project = self.base / "project"
        self.project.mkdir()
        self.skill = self.base / "SKILL.md"
        self.work = self.rules / "work.md"
        self.tracked = self.rules / "tracked.md"
        self.skill.write_bytes(b"x" * 2863)
        self.work.write_bytes(b"x" * 3738)
        self.tracked.write_bytes(b"x" * 4944)

    def route(self, mode, *more, ok=True):
        output = io.StringIO()
        switch = "--size" if mode == "discussion" else "--mode"
        with patch.object(cli, "SKILL_DIR", self.base), contextlib.redirect_stdout(output), \
                contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(["--root", str(self.project), "route", switch, mode, "--json", *more])
        self.assertFalse(list(self.project.iterdir()))
        if ok:
            self.assertEqual(code, 0)
            return json.loads(output.getvalue())
        self.assertNotEqual(code, 0)

    def test_missing_only_blocks_the_consuming_route(self):
        self.tracked.unlink()
        self.route("direct")
        self.route("tracked", ok=False)
        self.work.unlink()
        self.route("discussion")
        self.route("direct", ok=False)
        self.skill.unlink()
        self.route("discussion", ok=False)

    def test_budget_exceeded_by_one_byte(self):
        for mode, file, limit in [("discussion", self.skill, 2863), ("direct", self.work, 6601),
                                  ("tracked", self.tracked, 11545)]:
            with self.subTest(mode=mode):
                orig = file.read_bytes()
                self.assertEqual(self.route(mode)["bytes"], limit)
                file.write_bytes(orig + b"x")
                self.route(mode, ok=False)
                file.write_bytes(orig)

    def test_individual_limit_independent_of_base_size(self):
        self.skill.write_bytes(b"x" * 2500)
        self.work.write_bytes(b"x" * 4096)
        self.route("direct")
        self.work.write_bytes(b"x" * 4097)
        self.route("direct", ok=False)
        self.work.write_bytes(b"x" * 3700)
        ui = self.rules / "ui.md"
        ui.write_bytes(b"x" * 6000)
        self.route("tracked", "--domain", "ui")
        ui.write_bytes(b"x" * 6001)
        self.route("tracked")
        self.route("tracked", "--domain", "ui", ok=False)

    def test_addon_required_once_and_unregistered_rule_refused(self):
        self.route("tracked", "--domain", "ui", ok=False)
        (self.rules / "ui.md").write_text("ui", encoding="utf-8")
        result = self.route("tracked", "--domain", "ui", "--domain", "desktop")
        self.assertEqual(result["rules"].count("rules/ui.md"), 1)
        self.assertEqual(result["bytes"], 11547)
        (self.rules / "other.md").write_bytes(b"other")
        with patch.object(cli.routes, "describe", return_value=dict(result, rules=["rules/work.md", "rules/tracked.md", "rules/other.md"])):
            self.route("tracked", ok=False)


class LaunchDuringReplacement(unittest.TestCase):
    def test_goal_replaced_before_executable_never_starts(self):
        import sys
        from goalteams import runner
        repo = Repo(git=False)
        self.addCleanup(repo.close)
        medium_goal(repo, tdd=False)
        repo.ok("plan", "apply")
        resolve = runner._resolve
        marker = repo.path / "old-executable"

        def replace(argv):
            repo.ok("goal", "new", "--done", "done", "--size", "medium", "--replace")
            return resolve(argv)

        with patch.object(runner, "_resolve", replace), contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            status = cli.main(["--root", str(repo.path), "run", "T1", "--kind", "affected", "--",
                               sys.executable, "-c", "from pathlib import Path; Path(%r).touch()" % str(marker)])
        self.assertNotEqual(status, 0)
        self.assertFalse(marker.exists())
        self.assertEqual(repo.events()[-1]["data"]["exit_code"], 126)
