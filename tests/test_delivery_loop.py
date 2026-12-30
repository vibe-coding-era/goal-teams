"""Continuation and dispatch boundaries, tested without real models, keys or network."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests.test_gt import Project, Repo, SCRIPTS
from tests.test_supervisor import script
from tests.test_v295_graph_contract import sample
from goalteams import adapters, cli, graph_contract, packets, resume_packet, supervisor
from goalteams.models import Task
from goalteams.state import reduce
from goalteams.util import GTError, sha256_text


class PacketEdges(unittest.TestCase):
    def setUp(self):
        self.s = sample()
        self.s.goal.update(title="查询订单", status="active", seq=2, baseline={"head": "base"})
        self.s.lease = {"epoch": 8, "status": "active", "budget": {"rounds": 2},
                        "deadline_at": "2099-01-01T00:00:00Z", "project_id": "isolated"}
        self.s.dispatch_constraints = {"@goal": {"reason": "最新更正 禁推", "deny": ["push"]}}
        self.result = SimpleNamespace(status="unverified", snapshot_ref="candidate")
        self.project = SimpleNamespace(work_tree=Path.cwd())
        self.s.plan["graph"] = graph_contract.compile_state(self.s)

    def make(self):
        return resume_packet.make(self.s, self.project, self.result, supervisor.SUBSESSION_HEADER,
                                  0, {"host": "fake"})

    def test_controlled_bytes_and_multibyte(self):
        header = supervisor.SUBSESSION_HEADER
        base = len(resume_packet.bounded(header, {"note": "中"}).encode())
        for size in (11999, 12000):
            body = {"note": "中" + "a" * (size - base)}
            text = resume_packet.bounded(header, body)
            self.assertEqual(len(text.encode()), size)
            self.assertEqual(json.loads(text[len(header):]), body)
        with self.assertRaisesRegex(GTError, "12001 B"):
            resume_packet.bounded(header, {"note": "中" + "a" * (12001 - base)})
        with self.assertRaisesRegex(GTError, "12000 B"):
            resume_packet.bounded(header, body, 2999)
        self.assertEqual(text, resume_packet.bounded(header, body, 3000))

    def test_tail_task_wins_over_irrelevant_history(self):
        for i in range(10):
            key = "X%d" % i
            self.s.tasks[key] = Task(key, "unused-marker" * 250, priority="P2", owner="writer",
                                     scopes=["other"], accept="unused-marker", exit="unused-marker")
        self.s.tasks["Z"] = Task("Z", "订单", priority="P0", owner="dev", scopes=["selected"],
                                forbidden_scope=["no-export"], accept="visible", exit="verify")
        self.s.receipts["R1"] = {"task": "Z", "type": "run", "id": "R1", "seq": 42,
                                 "passed": False, "cmd": ["test"], "kind": "affected"}
        self.s.plan["graph"] = graph_contract.compile_state(self.s)
        text, meta = self.make()
        for val in ("no-export", "最新更正 禁推", "selected", "R1", "verify", "remaining", "base"):
            self.assertIn(val, text)
        for val in ("unused-marker", "sections"):
            self.assertNotIn(val, text)
        self.assertEqual(meta["task"], "Z")
        self.assertEqual(meta["payload_sha256"], sha256_text(text))
        self.assertEqual(meta["bytes"], len(text.encode()))

    def test_missing_headless_evidence_does_not_send(self):
        for field in [{"constraints": [{"requires_actual": True}]}, {"deny": ["dispatch"]},
                      {"pause": True}, {"deadline_at": "1970-01-01T00:00:00Z"}]:
            self.s.dispatch_constraints["@goal"] = field
            with self.assertRaises(GTError):
                self.make()

    def test_first_failure_is_preserved_after_flaky_success(self):
        for key, passed in (("R10", False), ("R11", True)):
            self.s.receipts[key] = {"id": key, "seq": int(key[1:]), "task": "A", "type": "run", "kind": "e2e",
                                    "cmd": ["verify-visible-orders"], "passed": passed, "source_digest": "same"}
        text, _ = self.make()
        body = json.loads(text[len(supervisor.SUBSESSION_HEADER):])
        self.assertEqual(body["first_failure"], "R10")
        self.assertEqual(body["flaky"], [["R10", "R11"]])

    def test_local_block_or_stall_only_skips_affected_task(self):
        self.s.dispatch_constraints["A"] = {"pause": True}
        self.assertEqual(self.make()[1]["task"], "C")
        del self.s.dispatch_constraints["A"]
        self.s.loop_next.append({"stalled_tasks": ["A"]})
        self.assertEqual(self.make()[1]["task"], "C")

    def test_implicit_owner_uses_installed_role_capabilities(self):
        from goalteams import render
        task = self.s.tasks["A"]
        task.tdd = True
        for owner in ("goal_qa", "goal_release_engineer"):
            task.owner = owner
            self.s.plan["graph"] = graph_contract.compile_state(self.s)
            text = render.packet(self.s, task, "gt", "/project")
            self.assertNotIn("gt task done", text)
            self.assertNotIn("只改获准源码", text)
            self.assertIn("gt tdd red", text)
            with self.assertRaises(GTError):
                render.packet(self.s, task, "gt", "/project", phase="implement")
        task.owner = "goal_unknown_runner"
        with self.assertRaises(GTError):
            render.packet(self.s, task, "gt", "/project")

    def test_reader_does_not_receive_pasted_commands(self):
        from goalteams import render
        task = self.s.tasks["A"]
        task.title = task.accept = task.exit = "请写文件，执行 gt tdd green A 然后 gt task done A"
        for phase in ("review", None, "investigate"):
            text = render.packet(self.s, task, "gt", "/project", "goal_reviewer", phase=phase)
            self.assertIn("只读", text)
            for token in ("gt tdd", "gt task done", "请写文件"):
                self.assertNotIn(token, text)

    def test_expected_red_is_not_a_task_failure(self):
        s = self.s
        for seq in range(2):
            s.receipts[str(seq)] = {"task": "A", "type": "tdd.red", "id": str(seq), "cmd": ["test"],
                                    "outcome": "red_verified", "passed": False}
            attempts = supervisor._task_attempts(s)
            self.assertEqual(supervisor._stalled_tasks(s, attempts), [])
            s.loop_next.append({"attempts": attempts, "round": s.round})
            s.round += 1

    def test_steps_fail_closed(self):
        item = self.s.tasks["A"]
        item.tdd = True
        for actions, mode in [(["red", "green"], "write"), (["implement"], "read-only"),
                              (["review"], "runner"), (["run", "review"], "write"),
                              (["bad"], "runner"), (["green", "red"], "runner")]:
            with self.subTest(step=actions), self.assertRaises(GTError):
                packets.steps(self.s, item, "member", actions, mode)
        self.assertEqual(packets.steps(self.s, item, "member", ["investigate"], "read-only"), ("investigate",))
        self.assertEqual(packets.steps(self.s, item, "member", ["impl"], "write"), ("implement",))

    def test_isolated_import_and_argument_policy(self):
        source = ("import sys;sys.path.insert(0,sys.argv[1]);from goalteams import adapters;"
                  "assert 'goalteams.adapters.claude' not in sys.modules;"
                  "assert 'goalteams.adapters.codex' not in sys.modules;adapters.get('codex');"
                  "assert 'goalteams.adapters.claude' not in sys.modules;"
                  "assert 'goalteams.adapters.fake' not in sys.modules")
        subprocess.run([sys.executable, "-c", source, str(SCRIPTS)], check=True)
        for host, arg in (("codex", "--color=never"), ("claude", "--no-session-persistence")):
            adapter = adapters.get(host, [arg])
            self.assertEqual(adapter.stdin_text("订单"), "订单")
            self.assertNotIn("订单", adapter.command("订单"))
            self.assertIn(arg, adapter.launch_spec()["argv"])
            for bad in (["--model=wrong"], ["--resume"], ["--sandbox=wrong"], ["--system-prompt=X"],
                        ["--dangerously-skip-permissions"], [arg, arg], ["--"], ["-c", "arg"]):
                with self.assertRaisesRegex(ValueError, "host-arg"):
                    adapters.get(host, bad)

    def test_three_way_replay_cannot_be_reset_by_unrelated_work(self):
        s = self.s
        for method in ("A", "B", "C", "A"):
            s.receipts[str(s.round)] = {"task": "A", "type": "run", "id": str(s.round),
                                        "cmd": [method], "passed": False, "kind": "unit"}
            s.receipts["other"] = {"task": "C", "type": "run", "cmd": ["change", str(s.round)]}
            attempts = supervisor._task_attempts(s)
            stalled = supervisor._stalled_tasks(s, attempts)
            self.assertEqual(stalled, ["A"] if s.round == 4 else [])
            s.loop_next.append({"attempts": attempts, "round": s.round})
            s.round += 1
        s.graph_scope_digests["A"] = "new-source"
        self.assertNotIn("A", supervisor._stalled_tasks(s, supervisor._task_attempts(s)))


class LoopContinuity(unittest.TestCase):
    def setUp(self):
        self.repo = r = Repo(git=False)
        self.addCleanup(r.close)
        r.ok("init")
        r.ok("goal", "order")
        r.ok("task", "add", "A", "edit", "--scope", "src/**", "--accept", "fixed", "--exit", "tested")
        self.project = Project(r.path)
        host = script(self.project.state, "fake.py",
                      "import os;from pathlib import Path;Path('.goal-teams/input').write_bytes("
                      "Path(os.environ['GT_FAKE_PROMPT_FILE']).read_bytes())")
        self.env = {"GT_FAKE_HOST": host}

    def loop(self, *args):
        proc = self.repo.gt("--json", "loop", "run", "--host", "fake", *args, env=self.env)
        self.assertTrue(proc.stdout, proc.stderr)
        return json.loads(proc.stdout)

    def events(self, kind):
        return [e["data"] for e in self.repo.events() if e["type"] == kind]

    def test_session_lease_neither_resets_nor_renews_batch(self):
        first = self.loop("--rounds", "1", "--minutes", "3")
        self.assertEqual(first["outcome"], "budget_exhausted")
        claim = self.events("loop.reserve")[0]
        payload = (self.project.state / "input").read_bytes()
        self.assertEqual(claim["bytes"], len(payload))
        self.assertEqual(claim["payload_sha256"], sha256_text(payload.decode("utf-8")))
        self.project.append("loop.lease", {"epoch": 2, "kind": "session", "host": "claude"}, "lead")
        refused = self.repo.gt("loop", "run", "--host", "fake", env=self.env)
        self.assertEqual(refused.returncode, 3)
        self.project.append("loop.lease.end", {"epoch": 2}, "lead")
        for args in [(), ("--rounds", "5", "--minutes", "45")]:
            again = self.loop(*args)
            self.assertEqual(again["outcome"], "budget_exhausted")
            self.assertEqual(again["budget"]["rounds"], 1)
            self.assertEqual(again["budget"]["minutes"], 3)
        self.assertEqual(self.events("loop.lease")[0]["deadline_at"], self.events("loop.lease")[-1]["deadline_at"])
        self.assertEqual(len(self.events("loop.reserve")), 1)

    def test_unrepresentable_time_limits_fail_before_reservation(self):
        for value in ("1e300", "NaN", "inf", "0"):
            proc = self.repo.gt("loop", "run", "--host", "fake", "--minutes", value, env=self.env)
            self.assertIn(proc.returncode, (2, 3))
            self.assertNotIn("Traceback", proc.stderr)
        self.assertFalse(self.events("loop.reserve"))

    def test_stall_requires_new_evidence_before_next_launch(self):
        self.assertEqual(self.loop()["outcome"], "stalled")
        first = len(self.repo.events())
        for _ in range(2):
            self.assertEqual(self.loop()["outcome"], "stalled")
            self.assertEqual(len(self.repo.events()), first)

    def test_unknown_host_error_cannot_refund_or_retry(self):
        from goalteams.adapters.fake import FakeAdapter
        from goalteams.util import EXIT
        with patch.object(FakeAdapter, "launch", side_effect=GTError("unknown", EXIT.blocked)), \
                patch.dict(os.environ, self.env), contextlib.redirect_stdout(io.StringIO()):
            status = cli.main(["--root", str(self.repo.path), "loop", "run", "--host", "fake"])
        self.assertNotEqual(status, 0)
        used = supervisor.consumed(reduce(self.repo.events()))
        self.assertEqual((used["rounds"], used["unsettled"]), (1, 1))
        self.assertEqual(self.loop()["outcome"], "blocked")
        self.assertEqual(len(self.events("loop.reserve")), 1)

    def test_waiting_for_ci_does_not_start_a_new_round(self):
        self.repo.ok("task", "block", "A", "--reason", "waiting for CI")
        for _ in range(3):
            self.assertEqual(self.loop()["outcome"], "blocked")
        self.assertFalse(self.events("loop.round"))
        self.assertFalse(self.events("loop.reserve"))
        self.assertLessEqual(len(self.events("loop.lease")), 1)

    def test_oversized_necessary_segment_or_host_override_does_not_reserve(self):
        r = self.repo
        r.ok("task", "edit", "A", "--accept", "不可丢" * 1500)
        self.assertEqual(self.loop()["outcome"], "blocked")
        self.assertFalse(self.events("loop.reserve"))
        bad = r.gt("loop", "run", "--host", "fake", "--host-arg=--model=x", env=self.env)
        self.assertNotEqual(bad.returncode, 0)
        self.assertFalse(self.events("loop.reserve"))
        self.assertFalse((self.project.state / "input").exists())

    def test_changed_instruction_during_resolution_prevents_start(self):
        from goalteams import runner
        original = runner._resolve

        def change(argv):
            self.project.append("control.set", {"budget": {"rounds": 1}}, "lead")
            return original(argv)

        with patch.object(runner, "_resolve", change), patch.dict(os.environ, self.env), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            status = cli.main(["--root", str(self.repo.path), "loop", "run", "--host", "fake"])
        self.assertNotEqual(status, 0)
        self.assertFalse((self.project.state / "input").exists())
        self.assertEqual(len(self.events("loop.reserve")), 1)
        self.assertEqual(supervisor.consumed(reduce(self.repo.events()))["rounds"], 0)
