import json
import shlex
import sys
import unittest
from unittest.mock import patch

from tests.test_gt import Repo, Project
from tests.test_supervisor import script
from goalteams import supervisor, state


class Limits(unittest.TestCase):
    def prepare(self, commands):
        r = self.repo = Repo(git=False)
        self.addCleanup(r.close)
        r.ok("init")
        args = ["goal", "checks", "--impact", "config_change"]
        for n, cmd in enumerate(commands):
            args += ["--done", str(n)]
            if cmd:
                args += ["--check", shlex.join([sys.executable, "-c", cmd])]
        r.ok(*args)
        r.ok("run", "T", "--kind", "affected", "--", sys.executable, "-c", "pass")
        r.ok("task", "done", "T")
        self.host = script(r.path / ".goal-teams", "worker.py", "print('session')")
        return r

    def execute(self, *args):
        proc = self.repo.gt("--json", "loop", "run", "--host", "fake", *args,
                            env={"GT_FAKE_HOST": self.host})
        self.assertTrue(proc.stdout, proc.stderr)
        return json.loads(proc.stdout)

    def test_limit_applies_to_each_repair(self):
        # Keep the short simulated clock boundary below independent of process startup.
        # The real worker must start and time out even on a busy Windows runner.
        probe = """from pathlib import Path
import time
started = Path('.goal-teams/repair-started')
if not started.exists():
    started.touch()
    time.sleep(30)
"""
        r = self.prepare([probe, "open('.goal-teams/late','w').close()"])
        # A fast host can finish settling a timed-out check before the next wall-clock tick.
        from goalteams.util import GTError
        stamp = "2026-10-18T08:00:00Z"
        with patch.object(supervisor, "now_iso", return_value=stamp):
            end, minutes = supervisor._deadline(state.reduce(r.events()), {"minutes": 0.02})
            self.assertEqual(end, "2026-10-18T08:00:01Z")
            clock = supervisor.Deadline(end, minutes, 100.0)
            with patch.object(supervisor.time, "monotonic", return_value=100.08):
                first = clock.limit(10)
            with patch.object(supervisor.time, "monotonic", return_value=100.08 + first + 0.03):
                with self.assertRaisesRegex(GTError, "timed_out"):
                    clock.limit(10)
        result = self.execute("--minutes", "0.2", "--round-minutes", "1")
        self.assertTrue((r.path / ".goal-teams/repair-started").is_file(), "first check did not start")
        self.assertFalse((r.path / ".goal-teams/late").exists(), "second command started after deadline")
        self.assertEqual(result["outcome"], "timed_out")
        self.assertFalse(any(e["type"] == "goal.finished" for e in r.events()))
        runs = [e["data"] for e in r.events() if e["type"] == "run" and e["data"]["kind"] == "acceptance"]
        self.assertEqual([x["exit_code"] for x in runs], [124])
        r.ok("rerun")
        r.ok("finish")

    def test_manual_wait_does_not_start_host(self):
        r = self.prepare([None])
        result = self.execute()
        self.assertEqual((result["outcome"], result["rounds_used"]), ("blocked", 0))
        self.assertFalse(any(e["type"] == "loop.reserve" for e in r.events()))

    def test_automatic_work_still_runs_with_manual_pending(self):
        r = self.prepare(["pass", None])
        result = self.execute()
        self.assertEqual(result["outcome"], "blocked")
        self.assertEqual(len([e for e in r.events() if e["data"].get("kind") == "acceptance"
                              and e["type"] == "run"]), 1)
        self.assertLessEqual(result["rounds_used"], 1)

    def test_backward_clock_cannot_renew_budget(self):
        r = self.prepare(["pass"])
        p = Project(r.path)
        p.append("loop.lease", {"epoch": 1, "pid": 999999,
                               "deadline_at": "2099-10-18T08:01:00Z", "budget": {"minutes": 1}}, "lead")
        p.append("loop.reserve", {"epoch": 1, "round": 1, "minutes": .75}, "lead")
        s = state.reduce(r.events())
        with patch.object(supervisor, "now_iso", return_value="2099-10-18T07:00:00Z"):
            deadline, left = supervisor._deadline(s, {"minutes": 1})
        self.assertEqual(deadline, "2099-10-18T08:01:00Z")
        self.assertLessEqual(left, .25)

    def test_time_spent_in_command_resolution(self):
        import time
        from goalteams import runner
        r = self.prepare(["pass"])
        marker = r.path / ".goal-teams/late"
        deadline = supervisor.Deadline("2099-10-18T08:00:00Z", .01, time.monotonic())
        resolve = runner._resolve

        def slow(argv):
            time.sleep(.75)
            return resolve(argv)
        with patch.object(runner, "_resolve", slow):
            result = runner.execute([sys.executable, "-c", "open('.goal-teams/late','w').close()"],
                                    r.path, marker.with_suffix(".log"), deadline.limit(10))
        self.assertFalse(marker.exists(), "expired during resolution")
        self.assertTrue(result["timed_out"])

    def test_implicit_doc_review_also_waits(self):
        r = self.prepare([])
        r.ok("goal", "docs", "--replace", "--impact", "docs_only")
        r.ok("task", "add", "D", "draft", "--kind", "doc", "--accept", "complete")
        r.ok("task", "done", "D")
        result = self.execute()
        self.assertEqual((result["outcome"], result["rounds_used"]), ("blocked", 0))

    def test_tool_update_cannot_renew(self):
        r = self.prepare([None])
        r.ok("control", "set", "--allow-tool", "Read")
        original = "2026-10-18T08:01:00Z"
        p = Project(r.path)
        p.append("loop.lease", {"epoch": 1, "pid": 999999, "budget": {"minutes": 1},
                               "deadline_at": original}, "lead")
        r.ok("control", "set", "--allow-tool", "Edit")
        dry = self.execute("--dry-run")
        self.assertEqual(dry["deadline_at"], original, "control change renewed deadline")
        self.assertEqual(dry["budget"]["minutes"], 1)

        import contextlib
        import io
        import os
        from goalteams import cli
        from goalteams.adapters.fake import FakeAdapter
        current = self.prepare([None])
        original_probe = FakeAdapter.probe

        def shrink(adapter):
            current.ok("control", "set", "--minutes", "1", "--rounds", "1")
            return original_probe(adapter)

        with patch.object(FakeAdapter, "probe", shrink), patch.dict(os.environ, GT_FAKE_HOST=self.host), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            result = cli.main(["--root", str(current.path), "loop", "run", "--host", "fake"])
        self.assertFalse(any(e["type"] == "loop.lease" for e in current.events()), "stale budget taken")
        self.assertEqual(result, 4)
        self.execute()
        lease = next(e["data"] for e in current.events() if e["type"] == "loop.lease")
        self.assertEqual((lease["budget"]["minutes"], lease["budget"]["rounds"]), (1, 1))
        self.assertEqual(lease["project_id"], Project(current.path).manifest()["project"]["id"])

    def test_expiry_after_admission_still_settles(self):
        import time
        from tests.test_plan_commit import fixture, task
        from goalteams import runner, evidence, planning
        r, ctx = fixture(self)
        planning.apply_plan(ctx, {"tasks": [task("A")]})
        clock = supervisor.Deadline("2099-10-18T08:00:00Z", .1, time.monotonic())
        ctx.limit_timeout = clock.limit
        ctx.project.time_guard = clock.guard
        original = runner.tmp_log

        def expire(folder):
            clock.end = time.monotonic() - 1
            return original(folder)
        with patch.object(runner, "tmp_log", expire):
            receipt, _ = evidence._run(ctx, ctx.state(refresh=True), "A", "affected", None,
                [sys.executable, "-c", "open('.goal-teams/unwanted','w').close()"], 10, r.path, [])
        self.assertEqual(receipt["exit_code"], 124)
        self.assertFalse(ctx.state(refresh=True).running)
        self.assertFalse((r.path / ".goal-teams/unwanted").exists())

    def test_mixed_exit_waits_only_after_affected(self):
        from tests.test_plan_commit import task
        from tests.test_completion import apply_plan
        r = self.prepare([])
        r.ok("goal", "tracked", "--mode", "tracked", "--impact", "config_change", "--done", "one", "--replace")
        apply_plan(r, {"tasks": [task("A", validator=None, exit_condition={
            "required_receipt_types": ["affected", "review"], "on_budget_exhaustion": "blocked"})]})
        r.ok("run", "A", "--kind", "affected", "--", sys.executable, "-c", "pass")
        r.ok("task", "done", "A")
        before = self.execute()
        self.assertEqual(before["rounds_used"], 0, "review is the only remaining task exit")
        self.assertEqual(before["outcome"], "blocked")
        r.write("src/A", "changed")
        self.assertGreater(self.execute()["rounds_used"], 0)
