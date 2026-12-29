"""Real discovery plus local substitutes for Actions responses. No credentials or remote calls."""
import unittest
from unittest.mock import patch

from tools import check
import acceptance

WORKFLOWS = check.ROOT / ".github/workflows"
SHA = "a" * 40


class Matrix(unittest.TestCase):
    def verify(self, data):
        with patch.object(acceptance, "load", return_value=data):
            return check.check_acceptance()[0]

    def test_unregistered_regression(self):
        data = acceptance.load()
        data["closed_suites"] = ["test_acceptance_contract"]
        for row in data["items"]:
            row["tests"] = [r for r in row.get("tests", []) if not r.startswith("test_acceptance_contract.")]
        refs = data["items"][4]["tests"]
        refs.extend("test_acceptance_contract.Verdicts.test_" + k
                    for k in ("known_failure_all_formats", "controls", "frozen_inputs"))
        self.assertTrue(self.verify(data))
        refs.pop()
        self.assertFalse(self.verify(data), "unregistered regression accepted")

    def test_discovery_and_claims(self):
        self.assertTrue(self.verify(acceptance.load()))
        for key, value, index in (("status", "passed", 30), ("status", "not_run", 0),
                                  ("reason", "", 14), ("tests", ["test_tools.CheckTests.setUp"], 0)):
            with self.subTest(key=key, value=value):
                data = acceptance.load()
                data["items"][index][key] = value
                self.assertFalse(self.verify(data), "unsupported coverage claim")


class ReleaseGate(unittest.TestCase):
    def setUp(self):
        self.names = ["test (ubuntu-24.04, Python 3.9)", "test (ubuntu-latest, Python 3.13)",
                      "check-macos", "release-asset-gate", "plugin-validate", "acceptance"]
        for platform, size in (("macos", 4), ("windows", 8)):
            self.names.extend("test (%s-latest, Python 3.13, shard %d/%d)" % (platform, i+1, size)
                              for i in range(size))
        self.run_data = dict(id=741, status="completed", conclusion="success", head_sha=SHA,
                             event="push", head_branch="main", path=".github/workflows/ci.yml")
        self.jobs = [dict(name=n, run_id=741, head_sha=SHA, status="completed", conclusion="success")
                     for n in self.names]

    def test_full_ci_before_build(self):
        ci = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
        release = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
        self.assertEqual(ci.count("tools/acceptance.py --run --json"), 1, "CI never settles actual claims")
        for name in self.names:
            self.assertIn("name: " + name + "\n", ci)
        self.assertIn("check.require_ci(", release)
        self.assertIn("actions: read", release)
        self.assertLess(release.index("check.require_ci("), release.index("tools/release.py build"))
        self.assertEqual(release.count("tools/release.py build"), 1)
        self.assertIn("actions/upload-artifact@", release)
        self.assertIn("gh run download", release)
        self.assertNotRegex(release, r"gh release (view|download).*\|\| true")
        self.assertIn("diff -r dist readback", release)

    def test_wrong_commit_incomplete_failed_and_foreign_jobs(self):
        self.assertTrue(hasattr(check, "require_ci"), "no CI verifier")
        check.require_ci(SHA, self.run_data, self.jobs)
        for key, bad in (("head_sha", "b"*40), ("conclusion", "failure"), ("event", "pull_request"),
                         ("head_branch", "topic"), ("path", ".github/workflows/other.yml")):
            with self.assertRaises(ValueError, msg=key):
                check.require_ci(SHA, dict(self.run_data, **{key: bad}), self.jobs)
        for i in range(len(self.jobs)):
            with self.assertRaises(ValueError):
                check.require_ci(SHA, self.run_data, self.jobs[:i] + self.jobs[i+1:])
        for change in (dict(run_id=1), dict(head_sha="b"*40), dict(status="in_progress"),
                       dict(conclusion="failure"), dict(conclusion="skipped")):
            jobs = self.jobs[:-1] + [dict(self.jobs[-1], **change)]
            with self.assertRaises(ValueError):
                check.require_ci(SHA, self.run_data, jobs)
        with self.assertRaises(ValueError):
            check.require_ci(SHA, self.run_data, self.jobs + self.jobs[:1])

    def test_original_assets_only(self):
        self.assertTrue(hasattr(check, "release_action"), "unknown release cannot authorize a build")
        choose = check.release_action
        self.assertEqual(choose(False, False, False), "build")
        self.assertEqual(choose(True, True, True), "readback")
        self.assertEqual(choose(False, True, True), "resume")
        for args in ((True, False, False), (False, True, False), (None, False, False)):
            with self.assertRaises(ValueError):
                choose(*args)


class BuildHistory(unittest.TestCase):
    """Execute the actual read-only preflight with fake Actions responses."""
    def probe(self, jobs, total=1, retry=False):
        import contextlib
        import io
        import json
        import os
        import subprocess
        import tempfile
        import textwrap
        from pathlib import Path
        gate = ReleaseGate()
        gate.setUp()
        workflow = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
        program = textwrap.dedent(workflow.split("python - <<'PYTHON'\n")[1].split("\n          PYTHON")[0])
        current = dict(id=81, run_attempt=2 if retry else 1, head_sha=SHA, status="in_progress")
        runs = [current] if retry else [current, dict(id=80, run_attempt=1, head_sha=SHA, status="completed")]

        def api(argv, **kwargs):
            if argv[0] == "git":
                return SHA
            path = argv[-1].split("{repo}/")[-1]
            if path.startswith("actions/workflows/ci"):
                return json.dumps({"workflow_runs": [gate.run_data]})
            if path.startswith("actions/runs/741/jobs"):
                return json.dumps({"jobs": gate.jobs, "total_count": len(gate.jobs)})
            if path.startswith("releases?"):
                return "[[]]"
            if path.startswith("actions/workflows/release"):
                return json.dumps([dict(total_count=len(runs), workflow_runs=runs)])
            if path.startswith("actions/runs/") and "/jobs?" in path:
                return json.dumps([dict(total_count=total, jobs=jobs)])
            self.fail(path)

        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "result"
            env = dict(GITHUB_OUTPUT=str(out), TAG="v1.2.3", GITHUB_SHA=SHA, ORIGINAL="", MANIFEST_SHA="",
                       GITHUB_RUN_ID="81", GITHUB_RUN_ATTEMPT=str(current["run_attempt"]))
            with patch.dict(os.environ, env), patch.object(subprocess, "check_output", side_effect=api), \
                    contextlib.redirect_stdout(io.StringIO()):
                try:
                    exec(program, {})
                except (ValueError, SystemExit):
                    self.assertFalse(out.exists())
                    return "blocked"
            return out.read_text(encoding="utf-8").strip()

    def test_incomplete_history_cannot_rebuild(self):
        def history(result):
            return [dict(id=8, status="completed", name="release",
                         steps=[dict(name="Build the release assets once", conclusion=result)])]

        for retry in (False, True):
            for jobs in ([], [dict(id=8, status="completed", name="release", steps=[])],
                         history(None), history("success"), history("failure")):
                with self.subTest(jobs=jobs, retry=retry):
                    self.assertEqual(self.probe(jobs, retry=retry), "blocked", "unknown history allowed build")
            self.assertEqual(self.probe(history("skipped"), retry=retry), "action=build")
