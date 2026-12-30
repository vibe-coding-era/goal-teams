import json
import shlex
import sys
import time
import unittest

from tests.test_gt import GT, Repo, Project


class ReceiptBinding(unittest.TestCase):
    def setUp(self):
        self.repo = Repo(git=False)
        self.addCleanup(self.repo.close)
        self.repo.ok("init")

    def test_inflight_reconfirmation_and_new_instance(self):
        repo = self.repo
        command = [sys.executable, "-c", "pass"]
        repo.ok("goal", "first", "--done", "original", "--check", shlex.join(command))
        edit = {"bound_delivery": True, "edit_done": {"id": "C1", "text": "original", "check": command}}
        script = ("import sys;sys.path.insert(0,%r);from goalteams.ledger import Project;"
                  "from pathlib import Path;Project(Path.cwd()).append('goal.update',%r,'lead')")
        replacement = [sys.executable, "-c", script % (str(GT.parent), edit)]
        Project(repo.path).append("goal.update", {"bound_delivery": True, "edit_done": {
            "id": "C1", "text": "inflight", "check": replacement}}, "lead")
        repo.gt("rerun")
        events = repo.events()
        first = next(e for e in events if e["type"] == "goal")
        update = next(e for e in events if e["type"] == "goal.update")
        launch = next(e for e in events if e["type"] == "run.started")
        receipt = next(e["data"] for e in events if e["type"] == "run")
        self.assertEqual(receipt.get("late"), "criterion_changed")
        self.assertEqual(receipt["started"], launch["seq"])
        for record in (launch["data"], receipt):
            self.assertEqual(record["goal_seq"], first["seq"])
            self.assertEqual(record["binding_seq"], update["seq"])
            self.assertEqual((record["name"], record["cmd"], record["cwd"]), ("C1", replacement, "."))
        repo.ok("rerun")
        self.assertEqual(json.loads(repo.gt("--json", "check").stdout)["criteria"][0]["status"], "passed")
        project = Project(repo.path)
        manifest = project.manifest()
        foreign = dict(manifest, project=dict(manifest["project"], id="other-project"))
        project._atomic_json(project.manifest_path, foreign)
        changed = json.loads(repo.gt("--json", "check").stdout)
        self.assertNotEqual(changed["criteria"][0]["status"], "passed", "foreign receipt counted")
        project._atomic_json(project.manifest_path, manifest)
        change = ("from pathlib import Path;import json;p=Path('.goal-teams/manifest.json');"
                  "m=json.loads(p.read_text(encoding='utf-8'));m['project']['id']='other-project';"
                  "p.write_text(json.dumps(m),encoding='utf-8')")
        result = repo.gt("run", "A", "--kind", "affected", "--", sys.executable, "-c", change)
        self.assertEqual([e["data"] for e in repo.events() if e["type"] == "run"][-1]["late"], "project_changed")
        self.assertNotIn("Traceback", result.stderr, "late diagnostic crashed")
        self.assertIn("late=project_changed", result.stderr)
        project._atomic_json(project.manifest_path, manifest)
        nested = [sys.executable, str(GT), "goal", "second", "--replace"]
        repo.gt("run", "A", "--kind", "affected", "--", *nested)
        last = [e["data"] for e in repo.events() if e["type"] == "run"][-1]
        self.assertEqual(last.get("late"), "goal_replaced")
        self.assertEqual(last["goal_seq"], first["seq"])

    def test_legacy_ambiguity_never_runs_automatically(self):
        repo = self.repo
        repo.ok("goal", "legacy")
        Project(repo.path).append("goal.update", {"add_done": [
            {"text": name, "check": [sys.executable, "-c", "pass"]} for name in ("month", "year")]}, "lead")
        repo.gt("rerun")
        self.assertFalse(any(e["type"] == "run.started" for e in repo.events()))
        self.assertEqual([c["status"] for c in json.loads(repo.gt("--json", "check").stdout)["criteria"]],
                         ["needs_confirmation"] * 2)

    def test_replaced_lease_cannot_certify_current_code(self):
        repo = self.repo
        repo.ok("goal", "first")
        p = Project(repo.path)
        env = {"GT_SUBSESSION": "1", "GT_LOOP_GOAL": "G1", "GT_LOOP_EPOCH": "1",
               "GT_LOOP_GOAL_SEQ": str(repo.events()[-1]["seq"])}
        env.update(GT_LOOP_PROJECT=p.manifest()["project"]["id"], GT_LOOP_ROOT=str(p.root.resolve()),
                   GT_LOOP_END=str(time.monotonic()+120), GT_LOOP_DEADLINE="2099-01-01T00:00:00Z")
        p.append("loop.lease", {"epoch": 1, "deadline_at": "2099-01-01T00:00:00Z"}, "lead")
        script = ("import sys;sys.path.insert(0,%r);from goalteams.ledger import Project;"
                  "from pathlib import Path;Project(Path.cwd()).append('loop.lease.end',{'epoch':1},'lead')")
        repo.gt("run", "A", "--kind", "affected", "--", sys.executable, "-c", script % str(GT.parent), env=env)
        receipts = [e["data"] for e in repo.events() if e["type"] == "run"]
        self.assertTrue(receipts, "already started command lost its receipt")
        landed = receipts[-1]
        self.assertEqual(landed["exit_code"], 0)
        self.assertEqual(landed.get("late"), "lease_changed")

    def test_error_before_discovery_does_not_count_as_red(self):
        repo = self.repo
        repo.write("test_missing.py", "import absent_fixture_gt_296\n")
        run = repo.gt("tdd", "red", "A", "--test", "test_missing.py", "--expect", "absent_fixture_gt_296",
                      "--", sys.executable, "-m", "unittest", "test_missing")
        self.assertNotEqual(run.returncode, 0, "missing fixture is not a failing assertion")
        red = [e["data"] for e in repo.events() if e["type"] == "tdd.red"][-1]
        self.assertEqual(red["outcome"], "red_invalid")
        self.assertNotEqual(repo.gt("tdd", "confirm", red["id"], "--expect", "absent_fixture_gt_296").returncode, 0)

        mismatch = repo.gt("tdd", "red", "A", "--test", "test_missing.py", "--expect", "AssertionError",
                           "--", sys.executable, "-m", "unittest", "test_missing")
        self.assertEqual(mismatch.returncode, 1)
        red = [e["data"] for e in repo.events() if e["type"] == "tdd.red"][-1]
        self.assertEqual(red["outcome"], "red_expect_mismatch", "preserve failure classification")
        self.assertNotEqual(repo.gt("tdd", "confirm", red["id"], "--expect", "absent_fixture_gt_296").returncode, 0)
        self.assertFalse(any(e["type"] == "tdd.confirm" and e["data"].get("matched") for e in repo.events()))

        repo.write("test_empty.py", "import unittest\n")
        repo.write("test_indent.py", "def test_one():\npass\n")
        repo.write("test_tab.py", "def test_one():\n\tpass\n        pass\n")
        repo.write("test_bad_load.py", "raise RuntimeError('load failed')\n")
        for signature, args in [
            ("AttributeError", ["-m", "unittest", "test_empty.NoSuchClass"]),
            ("IndentationError", ["-m", "unittest", "test_indent"]),
            ("TabError", ["-m", "unittest", "test_tab"]),
            ("RuntimeError", ["-m", "unittest", "test_bad_load"]),
            ("can't open file", ["missing-script-296.py"]),
        ]:
            for direct in (True, False):
                with self.subTest(signature=signature, direct=direct):
                    result = repo.gt("tdd", "red", "A", "--test", "test_empty.py",
                                     "--expect", signature if direct else "AssertionError",
                                     "--", sys.executable, *args)
                    record = [e["data"] for e in repo.events() if e["type"] == "tdd.red"][-1]
                    self.assertIn(signature, (repo.path / record["log"]).read_text(encoding="utf-8"))
                    self.assertNotEqual(result.returncode, 0, "loader failure must not certify Red")
                    self.assertEqual(record["outcome"], "red_invalid" if direct else "red_expect_mismatch")
                    confirm = repo.gt("tdd", "confirm", record["id"], "--expect", signature)
                    self.assertNotEqual(confirm.returncode, 0, "loader failure must not certify Red")
                    self.assertFalse(any(e["type"] == "tdd.confirm" and e["data"]["red"] == record["id"]
                                         for e in repo.events()))

    def test_unbound_manual_pass_does_not_raise_assurance(self):
        repo = self.repo
        repo.ok("goal", "manual", "--done", "signed")
        Project(repo.path).append("goal.accept", {"item": "C1", "quote": "accepted",
                                  "result": "pass", "assurance": "external_independent"}, "lead")
        row = json.loads(repo.gt("--json", "check").stdout)["criteria"][0]
        self.assertNotEqual(row["status"], "passed")
        repo.ok("goal", "accept", "--item", "C1", "--result", "pass", "--quote", "confirmed")
        current = json.loads(repo.gt("--json", "check").stdout)["criteria"][0]
        self.assertEqual((current["status"], current["assurance"]), ("passed", "self_reported"))
        project = Project(repo.path)
        manifest = project.manifest()
        project._atomic_json(project.manifest_path, dict(manifest, project=dict(manifest["project"], id="other")))
        changed = json.loads(repo.gt("--json", "check").stdout)
        self.assertNotEqual(changed["criteria"][0]["status"], "passed", "foreign quote counted")

    def test_missing_runner_not_red(self):
        self.repo.write("test.py", "assert False")
        r = self.repo.gt("tdd", "red", "A", "--test", "test.py", "--expect", "absent_fixture_gt_296",
                         "--", sys.executable, "-B", "-m", "absent_fixture_gt_296")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual([e["data"]["outcome"] for e in self.repo.events() if e["type"] == "tdd.red"],
                         ["red_invalid"])
