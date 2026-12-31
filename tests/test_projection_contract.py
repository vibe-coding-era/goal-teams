"""Q09–Q13. Reducer contracts from ledger payloads, independent of CLI parsing."""
import copy
import statistics
import time
import unittest
from unittest import mock

from tests.test_gt import SCRIPTS
from goalteams import checks, graph_budget as budget, graph_contract as graph, models
from goalteams.state import State, STRUCTURAL_KEYS, reduce
from goalteams.util import GTError


def emit(state, event_type, **data):
    event = {"type": event_type, "seq": state.last_seq + 1, "data": data}
    state.apply(event)
    return event


def goal(legacy=False):
    s = State()
    emit(s, "goal", id="G1", title="Build", criteria=[{"text": "甲", "check": ["a"]}, "乙"],
         **({} if legacy else {"bound_delivery": True}))
    return s


def edit(state, cid, text, check):
    return emit(state, "goal.update", edit_done={"id": cid, "text": text, "check": check}, bound_delivery=True)


class SpecificationTests(unittest.TestCase):
    def test_q09_each_field_and_display_only_edits(self):
        changes = dict(accept="ok", exit="checked", validator="qa", owner="dev", deps=["B"],
                       scopes=["src/**"], kind="doc", tdd=True, artifacts=["out"], parent="B",
                       budget=dict(budget.DEFAULT_LIMITS), requirement_refs=["criterion:C1"],
                       consumer_refs=["criterion:C2"], forbidden_scope=["private/**"],
                       exit_condition={"required_receipt_types": ["review"], "on_budget_exhaustion": "blocked"})
        self.assertEqual(set(changes), set(models.SPEC_FIELDS))
        self.assertEqual(set(changes) | {"release_stage", "delivery_kind"}, STRUCTURAL_KEYS)
        self.assertEqual(STRUCTURAL_KEYS | {"id", "title", "priority"}, set(models.TASK_INPUT_FIELDS))
        for key, value in dict(changes, title="new", priority="P0", delivery_kind="feature", release_stage="release_readback").items():
            with self.subTest(field=key):
                s = goal()
                emit(s, "task.add", id="A", title="A")
                emit(s, "task.add", id="B", title="B")
                old = checks.spec_digest(s.tasks["A"])
                baseline = graph.compile_state(s)
                emit(s, "task.edit", id="A", changes={key: value}, bound_delivery=True)
                structural = key not in ("title", "priority")
                self.assertEqual(s.plan["revision"], 2 + int(structural))
                self.assertEqual(old != checks.spec_digest(s.tasks["A"]), structural)
                self.assertEqual(s.tasks["A"].updated_seq, 4)
                if key not in ("release_stage", "delivery_kind"):  # the complete staged chain has its own release suite
                    self.assertEqual(baseline["sha256"] != graph.compile_state(s)["sha256"], structural)
                emit(s, "task.edit", id="A", changes={key: value}, bound_delivery=True)
                self.assertEqual(s.plan["revision"], 2 + int(structural))

    def test_q09_plan_apply_display_changes_keep_the_graph(self):
        s = goal()
        emit(s, "plan.applied", bound_delivery=True, tasks=[{"id": "A", "title": "first"}])
        baseline = graph.compile_state(s)
        emit(s, "graph.frozen", graph=baseline)
        emit(s, "plan.applied", bound_delivery=True, tasks=[{"id": "A", "title": "second", "priority": "P0"}])
        self.assertEqual(s.tasks["A"].title, "second")
        self.assertEqual(s.tasks["A"].priority, "P0")
        self.assertEqual(s.plan["revision"], 1, "display-only plan invalidated evidence")
        self.assertEqual(graph.compile_state(s), baseline)
        emit(s, "plan.applied", bound_delivery=True, tasks=[{"id": "A", "owner": "dev", "accept": "ok"}])
        self.assertEqual(s.plan["revision"], 2)
        emit(s, "plan.applied", tasks=[{"id": "A", "title": "third"}])
        self.assertEqual(s.plan["revision"], 3, "legacy plans always advanced the revision")

    def test_q09_legacy_fingerprints_and_revision(self):
        s = reduce([{"schema": "goal-teams/event@1", "seq": 1, "type": "goal",
                     "data": {"id": "G1", "title": "Build", "done": ["甲"]}},
                    {"seq": 2, "type": "task.add", "data": {"id": "A", "title": "Build A"}}])
        self.assertEqual(checks.spec_digest(s.tasks["A"]),
                         "b661d2fd5729c4886c055cb59351ee922a7b93abce4624cb825f77789a228cfd")
        self.assertEqual(graph.compile_state(s)["sha256"],
                         "8a8254d948a26d96c506aa7d2e139dfe943ec9d21cec0b234620e70724b4e1a8")
        emit(s, "goal.update", add_done=["乙", "丙"])
        self.assertEqual(s.plan["revision"], 1)
        emit(s, "task.edit", id="A", changes={"tdd": False})
        self.assertEqual(s.plan["revision"], 2)
        emit(s, "task.edit", id="A", changes={"owner": "dev", "validator": "qa"})
        self.assertEqual(s.plan["revision"], 3)


class BindingTests(unittest.TestCase):
    def test_q10_command_and_quote_cannot_revive(self):
        s = goal()
        emit(s, "run.started", kind="acceptance", goal="G1", name="C1", cmd=["a"])
        emit(s, "run", id="R3", kind="acceptance", name="C1", started=2, cmd=["a"], passed=True)
        emit(s, "goal.accept", item="C2", result="pass", quote="ok")
        self.assertEqual(len(s.criterion_runs("C1")), 1)
        edit(s, "C1", "乙", ["a"])
        edit(s, "C1", "甲", ["a"])
        self.assertFalse(s.criterion_runs("C1"), "old command revived after text round trip")
        self.assertEqual(s.latest_acceptance("C2")["quote"], "ok")
        self.assertEqual(s.binding_seqs, {"C1": 6, "C2": 1})
        edit(s, "C2", "乙", ["b"])
        edit(s, "C2", "乙", None)
        self.assertIsNone(s.latest_acceptance("C2"))
        emit(s, "goal.accept", item="C2", result="pass", quote="new")
        edit(s, "C2", "乙", None)
        self.assertIsNone(s.latest_acceptance("C2"))
        self.assertEqual(s.binding_seqs, {"C1": 6, "C2": 10})
        self.assertEqual(s.plan["revision"], 4)
        self.assertEqual(s.goal_seq, 1)
        self.assertEqual(s.run_starts[2]["name"], "C1")
        self.assertEqual(len(s.acceptances), 2)
        self.assertIn("R3", s.receipts)

    def test_q10_inflight_and_batch(self):
        s = goal()
        emit(s, "run.started", kind="acceptance", name="C1", cmd=["a"])
        edit(s, "C1", "甲", ["a"])
        emit(s, "run", id="R4", kind="acceptance", name="C1", started=2, cmd=["a"], passed=True)
        self.assertFalse(s.criterion_runs("C1"))
        emit(s, "plan.freeze")
        emit(s, "goal.update", bound_delivery=True, add_done=[{"text": "丙"}, {"text": "丁"}], mode="direct")
        self.assertEqual(s.binding_seqs, {"C1": 3, "C2": 1, "C3": 6, "C4": 6})
        self.assertEqual(s.plan["revision"], 2)
        self.assertFalse(s.plan["frozen"])
        emit(s, "goal", id="G1", title="Another", done=["甲"])
        self.assertEqual(s.goal_seq, 7)
        self.assertEqual(s.binding_seqs, {"C1": 7})
        self.assertFalse(s.run_starts)

    def test_q10_explicit_quote_owner_and_binding_must_match(self):
        s = goal()
        emit(s, "goal", id="G1", title="Another", done=["甲", "乙"], bound_delivery=True)
        emit(s, "goal.accept", item="C2", goal="G1", goal_seq=1, result="pass", quote="old")
        self.assertIsNone(s.latest_acceptance("C2"))
        edit(s, "C2", "乙2", None)
        emit(s, "goal.accept", item="C2", goal="G1", goal_seq=2, binding_seq=2, result="pass", quote="old")
        self.assertIsNone(s.latest_acceptance("C2"))
        emit(s, "goal.accept", item="C2", goal="G1", goal_seq=2, binding_seq=4, result="pass", quote="current")
        self.assertEqual(s.latest_acceptance("C2")["quote"], "current")
        emit(s, "run", id="R7", goal="G1", goal_seq=2, binding_seq=1, kind="acceptance",
             name="C1", cmd=["a"], passed=True)
        self.assertFalse(s.criterion_runs("C1"))

    def test_q12_unbudgeted_launch_cannot_be_repaired_by_later_freeze(self):
        for legacy in (True, False):
            s = goal(legacy)
            emit(s, "task.add", id="A", title="A")
            emit(s, "run.started", goal="G1", task="A", **({} if legacy else {"goal_seq": 1}))
            emit(s, "run", id="R4", task="A", started=3, passed=True)
            emit(s, "graph.frozen", graph=graph.compile_state(s))
            self.assertEqual(bool(s.graph_errors), not legacy)
            self.assertEqual(bool(graph.structural_problems(s)), not legacy)
            if not legacy:
                self.assertIn("seq 3", s.graph_errors[0])

    def test_q11_legacy_ambiguity_is_local_and_reconfirmable(self):
        s = goal(legacy=True)
        items = [{"text": text, "check": ["a"]} for text in ("丙", "丁")]
        history = copy.deepcopy(items)
        emit(s, "goal.update", add_done=items)
        emit(s, "goal.update", add_done=[{"text": "戊", "check": ["a"]}])
        emit(s, "goal.update", edit_done={"id": "C1", "text": "a2"})
        emit(s, "goal.update", edit_done={"id": "C2", "text": "b2"})
        self.assertEqual(set(s.suspect_criteria), {"C1", "C3", "C4"})
        self.assertEqual(s.binding_seqs, {"C1": 4, "C2": 5, "C3": 2, "C4": 2, "C5": 3})
        emit(s, "goal.update", bound_delivery=True, add_done=items)
        edit(s, "C3", "丙", ["a"])
        self.assertEqual(s.binding_seqs["C3"], 7)
        self.assertEqual(set(s.suspect_criteria), {"C1", "C4"})
        self.assertEqual(items, history)
        emit(s, "goal.finished")
        self.assertFalse(s.suspect_criteria)


def setup_events(size):
    s = State()
    events = [emit(s, "goal", id="G1", title="Build", bound_delivery=True)]
    for task in ("A", "B"):
        events.append(emit(s, "task.add", id=task, title=task, budget={
            "work_units": size, "attempts": size, "revalidations": size, "context_tokens": 20}))
    events.append(emit(s, "graph.frozen", graph=graph.compile_state(s)))
    return events


def debit(s, task, operation, recheck=False):
    # Construct an event independently from the production admission/charge function.
    amounts = {"work_units": 1, "attempts": int(not recheck), "revalidations": int(recheck)}
    row = {"schema": "goal-teams/graph-charge@1", "goal_id": "G1", "task_id": task,
           "graph_digest": s.plan["graph"]["sha256"], "plan_revision": s.plan["revision"],
           "operation": operation, "kind": "revalidation" if recheck else "implementation", "amounts": amounts}
    return dict(row, sha256=budget.digest(row))


class ConsumptionTests(unittest.TestCase):
    def test_q12_q13_mixed_prefixes_match_full_replay_and_independent_totals(self):
        events = setup_events(4)
        s = reduce(events)

        def step(kind, expected, **data):
            events.append(emit(s, kind, **data))
            fresh = reduce(events)
            projected = budget.status(s)
            self.assertEqual(projected, budget.status(fresh))
            self.assertEqual(s.graph_errors, [])
            self.assertEqual(set(projected["tasks"]), set(expected))
            for key, (attempts, checks_) in expected.items():
                used = {"work_units": attempts + checks_, "attempts": attempts, "revalidations": checks_}
                self.assertEqual(projected["tasks"][key]["consumed"], used)
                self.assertEqual(projected["tasks"][key]["remaining"], {k: 4-v for k, v in used.items()})
            self.assertEqual(graph.structural_problems(s), graph.structural_problems(fresh))

        first = {"A": (1, 0), "B": (0, 0)}
        both = {"A": (1, 0), "B": (1, 0)}
        step("run.started", first, goal="G1", task="A", graph_charge=debit(s, "A", "x"))
        step("run.started", both, goal="G1", task="B", graph_charge=debit(s, "B", "y"))
        step("run.interrupted", both, started=5, original=copy.deepcopy(s.running[5]), goal="G1", reason="stopped",
             passed=False, confirmed_stopped=True, pid_observation="not_alive")
        self.assertFalse(s.recovery_errors)
        step("graph.context", both, estimated_tokens=20)
        step("graph.context", both, estimated_tokens=20)
        after = {"A": (1, 1), "B": (1, 0)}
        step("run.started", after, goal="G1", task="A", graph_charge=debit(s, "A", "z", True))
        step("task.state", after, id="B", to="cancelled")
        step("graph.frozen", {"A": (1, 1)}, graph=graph.compile_state(s))
        with self.assertRaises(GTError):
            budget.charge(s, "A", "implementation", "y")
        emit(s, "goal", id="G1", title="fresh")
        emit(s, "task.add", id="A", title="A")
        emit(s, "graph.frozen", graph=graph.compile_state(s))
        self.assertEqual(budget.status(s)["events"], 0)
        self.assertEqual(budget.charge(s, "A", "implementation", "x")["operation"], "x")

    def test_q12_historical_graph_drift_blocked_even_without_revision_change(self):
        s = reduce(setup_events(4))
        emit(s, "goal.update", add_done=["new legacy criterion"])
        emit(s, "run.started", task="A", goal="G1", graph_charge=debit(s, "A", "x"))
        self.assertTrue(s.graph_errors, "charged against a drifted legacy graph")
        self.assertIn("seq 6", s.graph_errors[0])
        self.assertEqual(budget.status(s)["events"], 0)
        emit(s, "graph.frozen", graph=graph.compile_state(s))
        self.assertTrue(graph.structural_problems(s))

    def test_q12_invalid_charges_block_after_revision(self):
        for fault in ("negative", "bool", "over", "duplicate", "goal", "goal_seq", "task", "revision", "digest"):
            with self.subTest(fault=fault):
                events = setup_events(1)
                s = reduce(events)
                events.append(emit(s, "run.started", task="A", goal="G1", graph_charge=debit(s, "A", "x")))
                row = debit(s, "A" if fault == "over" else "B", "x" if fault == "duplicate" else "y")
                if fault in ("negative", "bool"):
                    row["amounts"]["attempts"] = -1 if fault == "negative" else True
                if fault == "goal":
                    row["goal_id"] = "G2"
                if fault == "revision":
                    row["plan_revision"] += 1
                if fault == "digest":
                    row["graph_digest"] = "other"
                del row["sha256"]
                row["sha256"] = budget.digest(row)
                events.append(emit(s, "run.started", task="A" if fault == "task" else row["task_id"],
                                   goal="G1", goal_seq=33 if fault == "goal_seq" else 1, graph_charge=row))
                self.assertTrue(s.graph_errors)
                self.assertIn("seq 6", s.graph_errors[0])
                events.append(emit(s, "task.edit", id="A", changes={"budget": dict(budget.DEFAULT_LIMITS)}))
                events.append(emit(s, "graph.frozen", graph=graph.compile_state(s)))
                self.assertEqual(budget.status(s), budget.status(reduce(events)))
                self.assertEqual(budget.status(s)["events"], 1)
                self.assertTrue(graph.structural_problems(s))
                with self.assertRaises(GTError):
                    budget.charge(s, "A", "implementation", "next")

    def test_q13_each_prefix_matches_independent_sum(self):
        events = setup_events(512)
        s = reduce(events)
        costs = []
        for i in range(512):
            task = "A" if i % 3 else "B"
            recheck = i % 5 in (3, 4)
            row = debit(s, task, "op%d" % i, recheck)
            emit(s, "run.started", goal="G1", task=task, graph_charge=row)
            costs.append((task, recheck))
            report = budget.status(s)
            self.assertFalse(report["errors"])
            for key in ("A", "B"):
                checks_ = [r for t, r in costs if t == key]
                expected = {"work_units": len(checks_), "attempts": checks_.count(False),
                            "revalidations": checks_.count(True)}
                self.assertEqual(report["tasks"][key]["consumed"], expected)
                self.assertEqual(report["tasks"][key]["remaining"], {k: 512 - v for k, v in expected.items()})

    def test_q13_one_validation_per_charge(self):
        counts = []
        validate = budget._validate
        for n in (64, 128, 256, 512):
            events = setup_events(n)
            initial = reduce(events)
            for i in range(n):
                events.append({"seq": i+5, "type": "run.started",
                               "data": {"goal": "G1", "task": "A", "graph_charge": debit(initial, "A", str(i))}})
            elapsed = []
            for _ in range(3):
                calls = 0

                def counted(row):
                    nonlocal calls
                    calls += 1
                    validate(row)

                with mock.patch.object(budget, "_validate", counted):
                    start = time.perf_counter()
                    s = reduce(events)
                    report = budget.status(s)
                    elapsed.append(round((time.perf_counter() - start) * 1000, 3))
                self.assertEqual(report["tasks"]["A"]["remaining"],
                                 {"work_units": 0, "attempts": 0, "revalidations": n})
                self.assertFalse(report["errors"])
                counts.append(calls)
            print("Q13 n=%d calls=%s replay_ms=%s median_ms=%s" % (n, counts[-3:], elapsed, statistics.median(elapsed)))
        self.assertEqual(counts, [n for n in (64, 128, 256, 512) for _ in range(3)])
