"""Exercise the actual writers with both contenders reading the same pre-state."""
import contextlib
import io
import json
import os
import sys
import time
import unittest
from unittest.mock import patch

from tests.test_gt import Repo, Project
from goalteams import cli


class Ownership(unittest.TestCase):
    def project(self, active=True):
        repo = Repo(git=False)
        self.addCleanup(repo.close)
        repo.ok("init")
        if active:
            repo.ok("goal", "first")
        return repo

    def test_same_snapshot_has_one_winner(self):
        for first, second in [("explicit", "explicit"), ("auto", "auto"),
                              ("auto", "explicit"), ("explicit", "auto"), ("replace", "replace")]:
            with self.subTest(first=first, second=second):
                repo = self.project(first == "replace")
                original = Project.append
                def args(mode, task):
                    if mode == "auto":
                        return ["run", task, "--kind", "affected", "--", sys.executable, "-c", "pass"]
                    return ["goal", task] + (["--replace"] if mode == "replace" else [])
                def race(p, kind, *a, **kw):
                    if kind == "goal":
                        repo.ok(*args(second, "winner"))
                    return original(p, kind, *a, **kw)
                cwd = os.getcwd()
                try:
                    os.chdir(repo.path)
                    with patch.object(Project, "append", race), contextlib.redirect_stdout(io.StringIO()), \
                            contextlib.redirect_stderr(io.StringIO()):
                        code = cli.main(args(first, "loser"))
                finally:
                    os.chdir(cwd)
                self.assertEqual(code, 4, "same pre-state must have a single winner")
                goals = [e["data"]["id"] for e in repo.events() if e["type"] == "goal"]
                self.assertEqual(goals, ["G1","G2"] if first == "replace" else ["G1"])
                self.assertNotIn("loser", json.dumps(repo.events()))

    def test_child_binding_and_normal_takeover(self):
        repo = self.project()
        p = Project(repo.path)
        env = {"GT_SUBSESSION":"1", "GT_LOOP_EPOCH":"1", "GT_LOOP_GOAL":"G1",
               "GT_LOOP_GOAL_SEQ":str(repo.events()[-1]["seq"])}
        env.update(GT_LOOP_PROJECT=p.manifest()["project"]["id"], GT_LOOP_ROOT=str(p.root.resolve()),
                   GT_LOOP_DEADLINE="2099-01-01T00:00:00Z", GT_LOOP_END=str(time.monotonic()+120))
        def lease(epoch):
            p.append("loop.lease", {"epoch":epoch, "deadline_at":"2099-01-01T00:00:00Z"}, "lead")
        def propose(binding):
            return repo.gt("propose", "--kind", "scope", "--text", "change task", env=binding).returncode
        lease(1)
        self.assertEqual(propose(env), 0)
        other = self.project()
        other_project = Project(other.path)
        other_project.append("loop.lease", {"epoch":1, "deadline_at":env["GT_LOOP_DEADLINE"]}, "lead")
        for key, bad in (("GT_LOOP_ROOT", str(other.path.resolve())), ("GT_LOOP_PROJECT","elsewhere"),
                         ("GT_LOOP_END", "0"), ("GT_LOOP_END","nan"), ("GT_LOOP_DEADLINE", "")):
            before = p.read_head()
            with self.subTest(key=key):
                self.assertNotEqual(propose(dict(env, **{key:bad})), 0, "stale dispatch accepted")
                self.assertEqual(p.read_head(), before)
        head = other_project.read_head()
        self.assertNotEqual(other.gt("memory","add","foreign",env=env).returncode, 0)
        self.assertEqual(other_project.read_head(), head)
        lease(2)
        before = p.read_head()
        self.assertNotEqual(propose(env), 0)
        self.assertNotEqual(propose({"GT_SUBSESSION":"1"}), 0)
        self.assertEqual(p.read_head(), before)
        env["GT_LOOP_EPOCH"] = "2"
        self.assertEqual(propose(env), 0)
        for args in (("auth", "grant", "--actions", "push", "--scope", "x"),
                     ("control", "set", "--rounds", "33")):
            self.assertEqual(repo.gt(*args, env=env).returncode, 3)
        p.append("loop.lease.end", {"epoch":2}, "lead")
        self.assertNotEqual(propose(env), 0)
        repo.ok("goal", "second", "--replace")
        lease(2)
        before = p.read_head()
        self.assertNotEqual(repo.gt("run", "A", "--kind", "affected", "--", sys.executable,
                                     "-c", "open('launched','w').close()", env=env).returncode, 0)
        self.assertFalse((repo.path/"launched").exists())
        self.assertEqual(p.read_head(), before)

    def test_no_child_bootstrap(self):
        repo = Repo(git=False)
        self.addCleanup(repo.close)
        self.assertNotEqual(repo.gt("run","A","--kind","affected","--",sys.executable,"-V",
                                    env={"GT_SUBSESSION":"1"}).returncode, 0)
        self.assertFalse((repo.path/".goal-teams").exists())

    def test_unknown_operation_cannot_be_lost(self):
        repo = self.project()
        repo.ok("auth","grant","--actions","push","--scope","fixture")
        op = json.loads(repo.ok("--json","operation","prepare","--action","push","--target","fixture"))["id"]
        action = ["operation","dispatch",op,"--",sys.executable,"-c",
                  "open('effect','a').write('x');raise SystemExit(1)"]
        self.assertNotEqual(repo.gt(*action).returncode, 0)
        self.assertNotEqual(repo.gt(*action).returncode, 0)
        self.assertNotEqual(repo.gt("goal","replacement","--replace").returncode, 0)
        self.assertEqual((repo.path/"effect").read_text(), "x")
        before = Project(repo.path).read_head()
        repo.gt("loop", "next", "--stop")
        self.assertEqual(Project(repo.path).read_head(), before, "stop bypassed pending reconciliation")
        repo.ok("operation","reconcile",op,"--",sys.executable,"-c","assert open('effect').read()=='x'")
        repo.ok("loop","decide","stop","--outcome","stopped")
        repo.ok("goal", "replacement")
        self.assertEqual(repo.events()[-1]["data"]["id"], "G2")

    def test_stale_child_cannot_start_operator_readback(self):
        import shlex
        repo = self.project()
        repo.ok("auth", "grant", "--actions", "push", "--scope", "fixture")
        readback = [sys.executable, "-c", "open('readbacks','a').write('x')"]
        op = json.loads(repo.ok("--json", "operation", "prepare", "--action", "push",
                                "--target", "fixture", "--readback", shlex.join(readback)))["id"]
        repo.ok("operation", "dispatch", op, "--", sys.executable, "-c", "pass")
        repo.gt("resume", "--readback", env={"GT_SUBSESSION": "1", "GT_LOOP_EPOCH": "old"})
        self.assertFalse((repo.path / "readbacks").exists(), "expired session started readback")
        repo.ok("resume", "--readback")
        self.assertEqual((repo.path / "readbacks").read_text(), "x")

    def test_cannot_reconcile_a_live_dispatch(self):
        import shlex
        from tests.test_gt import GT
        repo = self.project()
        repo.ok("auth", "grant", "--actions", "push", "--scope", "fixture")
        absent = shlex.join([sys.executable, "-c", "raise SystemExit(1)"])
        op = json.loads(repo.ok("--json", "operation", "prepare", "--action", "push",
                                "--target", "fixture", "--readback", absent))["id"]
        nested = [sys.executable, str(GT), "operation", "reconcile", op]
        command = "import subprocess;open('result','w').write(str(subprocess.call(%r)))" % nested
        repo.ok("operation", "dispatch", op, "--", sys.executable, "-c", command)
        self.assertEqual((repo.path / "result").read_text(), "3", "premature readback of live dispatch")
        self.assertEqual(repo.gt("operation", "reconcile", op).returncode, 1)
        repo.ok("goal", "next", "--replace")

    def test_first_goal_help_uses_current_mode(self):
        repo = self.project(False)
        result = repo.gt("task", "list")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("--size", result.stderr)
        self.assertIn("--mode tracked", result.stderr)
