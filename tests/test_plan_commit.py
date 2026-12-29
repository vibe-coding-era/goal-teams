"""Q14–Q16: interleave a real CLI plan writer and a second ledger writer at the commit boundary."""
import argparse
import json
import subprocess
import sys
import unittest
from pathlib import Path

from tests.test_gt import Repo, SCRIPTS
from goalteams import graph_budget, graph_contract, planning
from goalteams.context import Ctx
from goalteams.ledger import init_state
from goalteams.state import reduce
from goalteams.util import GTError

CASES = json.loads(Path(__file__).with_name("plan_interleavings.json").read_text(encoding="utf-8"))
# The pause is in the child harness, outside the lock. Neither writer bypasses Project.append.
WRITER = """
import sys
sys.path.insert(0, sys.argv[1])
from goalteams.context import Ctx
from goalteams.cli import main
append = Ctx.append
def pause(ctx, kind, *args, **kwargs):
    if kind == 'plan.applied':
        print('validated', flush=True)
        if sys.stdin.readline().strip() != 'commit':
            raise SystemExit(9)
    return append(ctx, kind, *args, **kwargs)
Ctx.append = pause
raise SystemExit(main(['plan', 'apply']))
"""


def task(name, **values):
    spec = {"id": name, "title": name, "scopes": ["src/" + name], "accept": "fits",
            "exit": "checked", "owner": "dev", "validator": "qa"}
    return dict(spec, **values)


def fixture(test):
    repo = Repo(git=False)
    test.addCleanup(repo.close)
    ctx = Ctx(argparse.Namespace(root=str(repo.path)))
    init_state(ctx.project, "test", "zh")
    ctx.project.append("goal", {"id": "G1", "title": "Build", "criteria": ["one"],
                                "mode": "tracked", "impact": "config_change", "bound_delivery": True}, "lead")
    return repo, ctx


def check(repo):
    repo.ok("run", "A", "--kind", "affected", "--", sys.executable, "-c", "pass")


class PlanCommitTests(unittest.TestCase):
    def test_q14_q15_process_interleavings(self):
        self.assertEqual(len(CASES), 12)
        for row in CASES:
            with self.subTest(scenario=row["id"]):
                self.race(row)

    def race(self, row):
        repo, ctx = fixture(self)
        project = ctx.project
        planning.apply_plan(ctx, {"tasks": [task("A"), task("B")]})
        name = row["id"]
        for _ in range(row["before_units"]):
            check(repo)
        if name == "edited_early":
            repo.ok("task", "edit", "A", "--title", "early")
        limit = dict(graph_budget.DEFAULT_LIMITS, work_units=row["limit"])
        plan = {"tasks": [{"id": "A", "budget": limit}]}
        repo.write(".goal-teams/plan.json", json.dumps(plan))
        with subprocess.Popen([sys.executable, "-c", WRITER, str(SCRIPTS)], cwd=repo.path, text=True,
                              encoding="utf-8", stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
            try:
                self.assertEqual(child.stdout.readline().strip(), "validated")
                if name == "add_item":
                    repo.ok("goal", "--add-done", "two")
                elif name == "edit_item":
                    repo.ok("goal", "--edit-done", "C1", "new")
                elif name in ("over_limit", "within_limit"):
                    check(repo)
                elif name == "annotation":
                    project.append("reflect", {"note": "ordinary"}, "lead")
                elif name in ("title", "priority", "accept"):
                    repo.ok("task", "edit", "A", "--" + name, "P0" if name == "priority" else "new")
                elif name == "edit_other":
                    repo.ok("task", "edit", "B", "--title", "other")
                elif name == "goal_stopped":
                    repo.ok("loop", "decide", "stop", "--outcome", "stopped", "--reason", "test")
                before = project.read_head()
                out, err = child.communicate("commit\n", timeout=30)
            finally:
                if child.poll() is None:
                    child.kill()
        self.assertEqual(child.returncode, 4 if row["conflict"] else 0, "stale plan committed: %s %s" % (out, err))
        after = project.read_head()
        self.assertEqual(after["seq"] - before["seq"], int(not row["conflict"]))
        if row["conflict"]:
            self.assertEqual(before, after)
        events = project.events()
        self.assertEqual(sum(e["type"] == "plan.applied" for e in events), 1 + int(not row["conflict"]))
        s = reduce(events)
        self.assertFalse(s.graph_errors)
        self.assertEqual(s.tasks["A"].title, {"title": "new", "edited_early": "early"}.get(name, "A"))
        self.assertEqual(s.tasks["B"].title, "other" if name == "edit_other" else "B")
        self.assertEqual(s.tasks["A"].priority, "P0" if name == "priority" else "P1")
        self.assertEqual(s.tasks["A"].accept, "new" if name == "accept" else "fits")
        self.assertEqual(s.tasks["A"].budget, None if row["conflict"] else limit)
        self.assertEqual(graph_budget.status(s)["events"], row["before_units"] + int(name in ("over_limit", "within_limit")))
        if name == "goal_stopped":
            self.assertEqual(s.goal["status"], "stopped")
            return
        if row["conflict"]:
            plan["tasks"][0]["budget"]["work_units"] = 4
            ctx.state(refresh=True)
            planning.apply_plan(ctx, plan)
        check(repo)
        self.assertEqual(graph_contract.structural_problems(reduce(project.events())), [])

    def test_q16_manual_and_file_share_graph_checks(self):
        _, ctx = fixture(self)
        planning.add_task(ctx, task("A"))
        planning.add_task(ctx, task("B", parent="A"))
        for changes in ({"deps": ["A"]}, {"deps": ["unknown"]}, {"consumer_refs": ["criterion:missing"]},
                        {"owner": "qa"}, {"budget": dict(graph_budget.DEFAULT_LIMITS, work_units=True)}):
            for manual in (True, False):
                with self.subTest(manual=manual, changes=changes):
                    head = ctx.project.read_head()
                    with self.assertRaises(GTError):
                        if manual:
                            planning.edit_task(ctx, ctx.task("B"), changes)
                        else:
                            planning.apply_plan(ctx, {"tasks": [task("B", **changes)]})
                    self.assertEqual(head, ctx.project.read_head())
        with self.assertRaises(GTError):
            planning.add_task(ctx, task("A"))
        with self.assertRaises(GTError):
            planning.apply_plan(ctx, {"tasks": [task("C"), task("C")]})
        with self.assertRaises(GTError):
            planning.add_task(ctx, task("C", requirement_refs=["task:unknown"]))
        with self.assertRaises(GTError):
            planning.apply_plan(ctx, {"tasks": [task("C", deps=["D"]), task("D", deps=["C"])]})
        planning.apply_current(ctx)
        s = reduce(ctx.project.events())
        self.assertEqual(s.plan["graph"]["ready_layers"], [["B"], ["A"]])
        self.assertEqual(graph_contract.structural_problems(s), [])

        # A frozen release plan can still collect the dedicated readback after an
        # ambiguous dispatch. It must neither open ordinary work nor clear the intent.
        from tests.test_release_stages import ReleaseStageTests, staged, PYTHON
        stages = ReleaseStageTests()
        self.addCleanup(stages.doCleanups)
        repo = stages.make()
        stages.prepared(repo, staged())
        repo.ok("auth", "grant", "--actions", "release", "--scope", "fixture")
        op = json.loads(repo.ok("--json", "operation", "prepare", "--action", "release",
                                "--target", "fixture only"))["id"]
        self.assertNotEqual(repo.gt("operation", "dispatch", op, "--", PYTHON, "-c", "raise SystemExit(7)").returncode, 0)
        state = Ctx(argparse.Namespace(root=str(repo.path))).state()
        self.assertEqual(state.operations[op]["state"], "unknown")
        self.assertEqual(graph_contract.ready_tasks(state), [])
        row = graph_contract.readiness(state)["R2"]
        self.assertEqual(row["action_reasons"].get("release_readback"), [],
                         "missing evidence-only release readback")
        self.assertTrue(row["action_reasons"]["done"])
        for action in ("start", "implementation", "revalidation"):
            self.assertTrue(row["action_reasons"][action])
        for field, value in [("state", "dispatched"), ("action", "install"), ("goal", "another")]:
            orig = state.operations[op][field]
            state.operations[op][field] = value
            with self.assertRaises(GTError):
                graph_contract.require_ready(state, "R2", "release_readback")
            state.operations[op][field] = orig
        from goalteams.checks import asset_set_digest
        from tests.test_release_stages import READBACK
        build = next(r for r in state.receipts.values() if r.get("kind") == "build")
        history = state.operations[op]["history"]
        probe = dict(id="probe", type="run", task="R2", kind="release", passed=True, cmd=READBACK,
                     release_probe=op, build=build["id"], assets_digest=asset_set_digest(build),
                     graph_digest=state.plan["graph"]["sha256"], code_digest=state.graph_code_digest,
                     source_digest=build["source_digest"], started=state.last_seq + 1, seq=state.last_seq + 2)
        state.receipts["probe"] = probe
        graph_contract.require_ready(state, "R2", "done")
        for field, value in (("assets_digest", "wrong"), ("source_digest", "stale"), ("manual", True),
                             ("graph_digest", "different"), ("build", "other"), ("cmd", history[0]["cmd"]),
                             ("seq", history[0]["seq"]), ("started", history[-1]["seq"])):
            with self.subTest(drift=field):
                state.receipts["probe"] = dict(probe, **{field: value})
                self.assertTrue(graph_contract.readiness(state)["R2"]["action_reasons"]["done"],
                                "foreign release evidence must not close recovery")
        state.receipts.pop("probe")
        state.operations["other"] = {"state": "unknown"}
        with self.assertRaises(GTError):
            graph_contract.require_ready(state, "R2", "release_readback")

        # A successful observation is not confirmation. Exercise both reconciliation
        # outcomes on the isolated CLI ledger, without retrying the external action.
        stages.accepted(repo, "R2", "release", READBACK)
        with self.subTest(recovery="manual without confirmation"):
            repo.ok("run", "-", "--kind", "release", "--manual", "--result", "pass",
                    "--note", "checked", "--evidence", "dist/a")
            result = json.loads(repo.gt("--json", "check").stdout)
            self.assertNotIn("passed", (result["axes"]["release"], result["gates"]["readback"]),
                             "manual observation bypassed unresolved intent")
        self.assertNotEqual(repo.gt("operation", "reconcile", op, "--", PYTHON, "-c",
                                    "raise SystemExit(1)").returncode, 0)
        ctx = Ctx(argparse.Namespace(root=str(repo.path)))
        failed = ctx.state()
        self.assertEqual(failed.operations[op]["state"], "failed")
        self.assertNotIn("I2", graph_contract.ready_tasks(failed),
                         "negative reconciliation allowed install")
        self.assertTrue(graph_contract.exit_problems(failed, failed.tasks["R2"]))
        repo.ok("operation", "reconcile", op, "--", *READBACK)
        confirmed = ctx.state(refresh=True)
        self.assertEqual(confirmed.operations[op]["state"], "confirmed")
        self.assertIn("I2", graph_contract.ready_tasks(confirmed))

        # A fresh once-only intent can recover the same target after a negative
        # reconciliation. Only an observation started after its confirmation counts.
        repo = stages.make()
        stages.prepared(repo, staged())
        repo.ok("auth", "grant", "--actions", "release", "--scope", "fixture")
        prepare = ("--json", "operation", "prepare", "--action", "release", "--target", "same target")
        old = json.loads(repo.ok(*prepare))["id"]
        for action in ("dispatch", "reconcile"):
            self.assertNotEqual(repo.gt("operation", action, old, "--", PYTHON, "-c",
                                        "raise SystemExit(1)").returncode, 0)
        new = json.loads(repo.ok(*prepare))["id"]
        self.assertNotEqual(old, new)
        repo.ok("operation", "dispatch", new, "--", PYTHON, "-c", "pass")
        repo.ok("operation", "confirm", new, "--", *READBACK)
        stages.accepted(repo, "R2", "release", READBACK)
        current = Ctx(argparse.Namespace(root=str(repo.path))).state()
        self.assertIn("I2", graph_contract.ready_tasks(current), "confirmed fresh intent stayed blocked")
        self.assertEqual(current.operations[old]["state"], "failed")
        successor = current.operations[new]
        launch = successor["history"][0]
        receipt = current.latest("R2", "run")
        for obj, key, value in ((successor, "target", "different"), (successor, "state", "unknown"),
                                (launch, "goal_seq", -1), (receipt, "started", launch["seq"])):
            with self.subTest(conflict=key):
                old_value, obj[key] = obj[key], value
                self.assertNotIn("I2", graph_contract.ready_tasks(current))
                obj[key] = old_value

    def test_q16_checked_plan_drift_requires_reapply(self):
        repo, ctx = fixture(self)
        planning.apply_plan(ctx, {"tasks": [task("A")]})
        repo.ok("task", "edit", "A", "--accept", "new acceptance")
        before = ctx.project.read_head()
        denied = repo.gt("run", "A", "--kind", "affected", "--", sys.executable, "-c", "print('ran')")
        self.assertNotEqual(denied.returncode, 0)
        self.assertEqual(before, ctx.project.read_head())
        repo.ok("plan", "apply")
        check(repo)

    def test_q16_draft_cannot_execute(self):
        repo, ctx = fixture(self)
        planning.add_task(ctx, {"id": "A", "title": "draft"})
        result = repo.gt("run", "A", "--kind", "affected", "--", sys.executable, "-c", "print('ran')")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(any(e["type"] == "run.started" for e in repo.events()))

    def test_q16_q17_drafts_do_not_start_or_close_via_id(self):
        for action in ("start", "done"):
            with self.subTest(action=action):
                repo, ctx = fixture(self)
                planning.add_task(ctx, {"id": "A", "title": "draft"})
                before = ctx.project.read_head()
                denied = repo.gt("task", action, "A")
                self.assertEqual(denied.returncode, 3, "draft lifecycle bypass")
                self.assertIn("accept", denied.stderr)
                self.assertEqual(ctx.project.read_head(), before)

    def test_q16_q17_legacy_start_can_prepare_but_not_execute_incomplete_code(self):
        repo, ctx = fixture(self)
        planning.add_task(ctx, {"id": "A", "title": "draft"})
        planning.add_task(ctx, {"id": "B", "title": "preparation", "accept": "defined"})
        planning.add_task(ctx, task("C"))
        repo.ok("task", "start", "B")
        s = reduce(repo.events())
        rows = graph_contract.readiness(s)
        self.assertFalse(rows["A"]["allowed_actions"])
        self.assertIn("accept", " ".join(rows["A"]["reasons"]))
        self.assertEqual(rows["B"]["allowed_actions"], ["start"])
        self.assertIn("scope", " ".join(rows["B"]["action_reasons"]["implementation"]))
        self.assertIn("implementation", rows["C"]["allowed_actions"])
        for key in ("A", "B"):
            for action in ("done", "implementation", "revalidation"):
                with self.assertRaises(GTError):
                    graph_contract.require_ready(s, key, action)
        before = ctx.project.read_head()
        self.assertEqual(repo.gt("task", "done", "B").returncode, 3)
        self.assertEqual(repo.gt("run", "B", "--kind", "affected", "--", sys.executable, "-c", "pass").returncode, 3)
        self.assertEqual(ctx.project.read_head(), before)
        repo.ok("task", "edit", "B", "--add-scope", "src/**", "--exit", "verified")
        repo.ok("run", "B", "--kind", "affected", "--", sys.executable, "-c", "pass")
        repo.ok("task", "done", "B")

    def test_q16_q17_rerun_does_not_refreeze_or_charge_a_draft(self):
        repo, ctx = fixture(self)
        planning.add_task(ctx, task("A"))
        marker = repo.path / "starts"
        repo.ok("run", "A", "--kind", "affected", "--", sys.executable, "-c",
                "with open('starts', 'a') as f: f.write('1')")
        repo.ok("task", "edit", "A", "--accept", "")
        before = ctx.project.read_head()
        retry = repo.gt("rerun", "A")
        self.assertEqual(retry.returncode, 3)
        self.assertEqual(marker.read_text(), "1")
        s = reduce(repo.events())
        self.assertEqual(graph_budget.status(s)["events"], 1)
        self.assertFalse(graph_contract.readiness(s)["A"]["allowed_actions"])
        self.assertEqual(before, ctx.project.read_head(), "rerun froze an incomplete draft")
        repo.ok("task", "edit", "A", "--accept", "restored")
        repo.ok("rerun", "A")
        self.assertEqual(marker.read_text(), "11")
