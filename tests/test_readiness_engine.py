"""Q17–Q19. Independent action, budget and converging-DAG oracles."""
import random
import statistics
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from tests.test_plan_commit import fixture, task
from tests.test_gt import Repo
from goalteams import graph_budget, graph_contract as graph, planning
from goalteams.state import State, Task, reduce
from goalteams.util import GTError


def freeze(deps):
    s = State()
    s.goal = {"id": "G1", "title": "graph", "status": "active"}
    for key, parents in deps.items():
        s.tasks[key] = Task(key, key, deps=parents, scopes=[key])
    s.plan["graph"] = graph.compile_state(s)
    s.graph_code_digest = "code"
    return s


def pass_task(s, task_id):
    s.tasks[task_id].state = "done"
    s.receipts[task_id] = {"id": task_id, "task": task_id, "type": "run", "kind": "affected",
                           "code_digest": "code", "passed": True, "graph_digest": s.plan["graph"]["sha256"]}


class ReadinessTests(unittest.TestCase):
    def test_q17_parent_blocker_failure_review_and_local_scope(self):
        s = freeze({"P": [], "A": [], "B": ["A"], "C": []})
        s.tasks["A"].parent = "P"
        s.plan["graph"] = graph.compile_state(s)
        for key in ("P", "B"):
            with self.assertRaises(GTError):
                graph.require_ready(s, key)
        self.assertEqual(graph.ready_tasks(s), ["A", "C"])
        s.tasks["A"].state = "blocked"
        self.assertEqual(graph.ready_tasks(s), ["C"])
        pass_task(s, "A")
        self.assertEqual(graph.ready_tasks(s), ["B", "C", "P"])
        s.receipts["A"]["passed"] = False
        self.assertEqual(graph.ready_tasks(s), ["A", "C"])
        s.receipts["A"]["passed"] = True
        s.tasks["A"].state = "accepted"
        s.tasks["A"].stale = True
        self.assertEqual(graph.ready_tasks(s), ["A", "C"])
        s.tasks["A"].stale = False
        s.graph_code_digest = "changed"
        s.graph_scope_digests["A"] = s.receipts["A"]["task_scope_digest"] = "local"
        self.assertIn("B", graph.ready_tasks(s))
        self.assertTrue(graph.completion_problems(s))
        s.graph_scope_digests["A"] = "other"
        self.assertNotIn("B", graph.ready_tasks(s))
        s.operations["O1"] = {"state": "unknown"}
        self.assertFalse(graph.ready_tasks(s), "unknown operation must stop independent work")
        s.operations.clear()
        s.unknown_events.append({"type": "new"})
        self.assertFalse(graph.ready_tasks(s))

    def test_q17_q18_axes_and_first_run(self):
        for attempts, rechecks, units, expected in ((1, 1, 2, ["revalidation"]), (1, 2, 1, []),
                                                    (2, 0, 2, ["start", "implementation"])):
            with self.subTest(attempts=attempts, rechecks=rechecks, units=units):
                s = freeze({"A": []})
                s.tasks["A"].budget = dict(graph_budget.DEFAULT_LIMITS, attempts=attempts,
                                           revalidations=rechecks, work_units=units)
                s.plan["graph"] = graph.compile_state(s)
                s.receipts["manual"] = {"id": "manual", "task": "A", "type": "run", "manual": True, "passed": True}
                self.assertEqual(graph.command_action(s, "A", "run"), "implementation")
                with self.assertRaises(GTError):
                    graph.require_ready(s, "A", "revalidation")
                row = graph_budget.charge(s, "A", "implementation", "run:1")
                s.apply({"seq": 1, "type": "run.started", "data": {"goal": "G1", "task": "A", "graph_charge": row}})
                s.apply({"seq": 2, "type": "run", "data": {"started": 1, "id": "R2", "task": "A", "passed": False}})
                self.assertEqual(graph.command_action(s, "A", "run"), "revalidation")
                self.assertEqual(graph.command_action(s, "A", "tdd.red"), "implementation")
                result = graph.readiness(s)["A"]
                self.assertEqual(result["allowed_actions"], expected)
                self.assertEqual(result["remaining"]["work_units"], units - 1)
                self.assertEqual(bool(graph.ready_tasks(s)), bool(expected))
                for action in ("start", "implementation", "revalidation"):
                    if action in expected:
                        graph.require_ready(s, "A", action)
                    else:
                        self.assertTrue(result["action_reasons"][action])
                        with self.assertRaises(GTError):
                            graph.require_ready(s, "A", action)

    def test_q17_q18_real_process_budget_competition_packet_and_force(self):
        repo, ctx = fixture(self)
        limit = dict(graph_budget.DEFAULT_LIMITS, attempts=1, revalidations=0, work_units=1)
        planning.apply_plan(ctx, {"tasks": [task("A", budget=limit), task("B", deps=["A"]),
                                          task("C", budget=dict(limit, context_tokens=1))]})
        marker = repo.path / "started"
        def run(key):
            return repo.gt("run", key, "--kind", "affected", "--", sys.executable, "-c",
                           "with open('started', 'a') as f: f.write('1')")
        self.assertNotEqual(repo.gt("task", "start", "B", "--force", "--reason", "test").returncode, 0)
        for key in ("B", "C"):
            self.assertNotEqual(run(key).returncode, 0)
        self.assertFalse(marker.exists())
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(run, ["A", "A"]))
        self.assertEqual(sum(r.returncode == 0 for r in results), 1)
        self.assertEqual(marker.read_text(), "1")
        self.assertEqual(graph_budget.status(reduce(repo.events()))["events"], 1)
        self.assertNotEqual(repo.gt("task", "start", "A").returncode, 0, "exhausted task reported startable")

    def test_q18_scope_allow_cannot_cancel_forbidden_pattern(self):
        repo = Repo()
        self.addCleanup(repo.close)
        repo.ok("init")
        repo.ok("goal", "checked", "--impact", "config_change")
        repo.ok("task", "add", "A", "code", "--scope", "src/**", "--forbid", "src/private/**")
        repo.ok("scope", "allow", "src/private/**", "--reason", "test")
        repo.write("src/private/a.py", "x=1")
        result = repo.gt("diff")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("src/private/a.py", result.stdout)


class ConvergingGraphTests(unittest.TestCase):
    def test_q19_independent_exit_oracle_and_snapshot_invalidation(self):
        rng = random.Random(296)
        for i in range(320):
            deps = {}
            for k in range(rng.randint(2, 10)):
                deps[str(k)] = sorted(key for key in deps if rng.random() < .4)
            s = freeze(deps)
            failed = set() if i % 4 == 0 else {key for key in deps if rng.random() < .4}
            unique = {}
            for key, parents in deps.items():
                pass_task(s, key)
                if key in failed:
                    s.receipts[key]["code_digest"] = "stale"
                own = ["任务 %s 的退出条件缺少当前 evidence 回执。" % key] if key in failed else []
                unique[key] = own + ["任务 %s 的前驱 %s 尚未满足退出条件。" % (key, p) for p in parents if unique[p]]
            self.assertEqual(graph.completion_problems(s), [msg for issues in unique.values() for msg in issues], i)
            s.receipts["0"]["code_digest"] = "later"
            self.assertTrue(graph.completion_problems(s))
            for r in s.receipts.values():
                r["code_digest"] = "code"
            self.assertEqual(graph.completion_problems(s), [])

    def test_q19_28_tasks_cost(self):
        for width in (1, 2):
            deps = {str(i): [str(j) for j in range(max(0, i//width*width-width), i//width*width)] for i in range(28)}
            s = freeze(deps)
            for key in deps:
                pass_task(s, key)
            times = []
            for _ in range(3):
                calls = 0
                def measured():
                    nonlocal calls
                    calls += 1
                    return []
                with mock.patch.object(s, "open_failures", measured):
                    started = time.perf_counter()
                    self.assertEqual(graph.completion_problems(s), [])
                    times.append(round((time.perf_counter() - started) * 1000, 3))
            print("Q19 width=%s calls=%s ms=%s median_ms=%s" % (width, calls, times, statistics.median(times)))
            with self.subTest(width=width):
                self.assertLessEqual(calls, 56)
            if hasattr(graph, "_exit_problems"):
                for judge in (graph.completion_problems, graph.readiness):
                    with mock.patch.object(graph, "_exit_problems", wraps=graph._exit_problems) as compute:
                        judge(s)
                    keys = [(args[1].id, args[2]) for args, _ in compute.call_args_list]
                    self.assertLessEqual(len(keys), 56)
                    self.assertEqual(len(keys), len(set(keys)))


class AdmissionPreviewTests(unittest.TestCase):
    def test_completed_tasks_offer_revalidation_without_start(self):
        s = freeze({"A": []})
        row = graph_budget.charge(s, "A", "implementation", "run:1")
        s.apply({"seq": 1, "type": "run.started", "data": {"goal": "G1", "task": "A", "graph_charge": row}})
        s.apply({"seq": 2, "type": "run", "data": {"started": 1, "id": "R2", "task": "A", "passed": True}})
        for status in ("done", "accepted"):
            with self.subTest(status=status):
                s.tasks["A"].state = status
                choice = graph.readiness(s)["A"]
                self.assertNotIn("start", choice["allowed_actions"], "closed task advertised start")
                self.assertIn("revalidation", choice["allowed_actions"])
                self.assertFalse(choice["auto_freeze"])
                graph.require_ready(s, "A", "revalidation")
                with self.assertRaises(GTError):
                    graph.require_ready(s, "A", "start")

    def test_legal_direct_and_tracked_drafts_preview_actual_freeze_without_writes(self):
        for mode in ("direct", "tracked"):
            with self.subTest(mode=mode):
                repo, ctx = fixture(self)
                if mode == "direct":
                    ctx.project.append("goal.update", {"mode": mode, "bound_delivery": True}, "lead")
                planning.add_task(ctx, task("A") if mode == "tracked" else {"id": "A", "title": "direct"})
                planning.add_task(ctx, task("B", deps=["A"]))
                before = ctx.project.read_head()
                s = reduce(repo.events())
                rows = graph.readiness(s)
                self.assertIn("start", rows["A"]["allowed_actions"], "valid draft cannot preview start")
                self.assertIn("implementation", rows["A"]["allowed_actions"])
                self.assertTrue(rows["A"]["auto_freeze"])
                self.assertEqual(rows["B"]["waiting"], ["A"])
                self.assertFalse(rows["B"]["allowed_actions"])
                self.assertNotIn("graph", s.plan)
                self.assertTrue(graph.structural_problems(s))
                self.assertEqual(ctx.project.read_head(), before)
                repo.ok("task", "start", "A")
                frozen = graph.readiness(reduce(repo.events()))
                self.assertEqual(frozen["A"]["allowed_actions"], rows["A"]["allowed_actions"])
                self.assertFalse(frozen["A"]["auto_freeze"])
                self.assertEqual(frozen["A"]["remaining"], rows["A"]["remaining"])
                self.assertNotEqual(repo.gt("task", "start", "B", "--force", "--reason", "test").returncode, 0)
                self.assertEqual(sum(e["type"] == "graph.frozen" for e in repo.events()), 1)

    def test_drifted_applied_graph_cannot_preview_or_force_freeze(self):
        repo, ctx = fixture(self)
        planning.apply_plan(ctx, {"tasks": [task("A")]})
        repo.ok("task", "edit", "A", "--accept", "changed")
        head = ctx.project.read_head()
        row = graph.readiness(reduce(repo.events()))["A"]
        self.assertFalse(row["allowed_actions"])
        self.assertFalse(row["auto_freeze"])
        self.assertNotEqual(repo.gt("task", "start", "A", "--force", "--reason", "test").returncode, 0)
        self.assertEqual(ctx.project.read_head(), head)
        repo.ok("plan", "apply")
        repo.ok("task", "start", "A")
