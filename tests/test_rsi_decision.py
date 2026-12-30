"""Independent synthetic trials. No planning files, model calls, or live adoption evidence."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools/rsi.py"
DATA = json.loads(Path(__file__).with_name("rsi_cases.json").read_text(encoding="utf-8"))
CASES = {row["id"]: row for row in DATA["cases"]}


def encode(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":")).encode()


def digest(x):
    return hashlib.sha256(encode(x)).hexdigest()


def trial(case_id="R01", races=False):
    """Build actual slots, immutable trace receipts and terminal observations from the design cases."""
    case = CASES[case_id]
    d = dict(DATA["defaults"], **case.get("override", {}))
    second = "batches" in case
    arms = ["S", "P0", "P1"] if second else ["X", "Y"]
    groups = DATA["interleavings"] if races else DATA["groups"]
    settings = {"runtime": digest("runtime"), "host": "host-3", "model": "m1", "effort": "high",
                "executor": "tester", "permissions": ["test"], "max_units": 100}
    manifest = dict(schema="rsi/study@1", study_id="lab", origin="synthetic", stage=2 if second else 1,
                    registrar="blind", judge="judge", proposer="author", evaluator=digest("judge-v1"),
                    command=["test", "suite"], methods=[digest("M0"), digest("M1")], base=digest("S"),
                    change={"method": digest("M1")}, config=settings, budget=240 if races else 120 if d["early_stop"] else 200,
                    currency="USD", noise=DATA["noise_limit"] if second else 0, min_gain=0,
                    min_groups=2, development=[digest("known")], batches=[])
    for i, values in enumerate(case.get("batches", [[]])):
        tasks = []
        batch = dict(id="B%d" % i, tasks=tasks)
        if second:
            batch.update(fault=digest(["fault", i]), proposals=[digest([i, "P0"]), digest([i, "P1"])])
            groups = {"fresh": ["N%d" % i]}
        for group, ids in groups.items():
            for q in ids:
                defects = [q + ".a"] + ([q + ".b"] if q == "Q09" else [])
                tasks.append(dict(id=q, group=group, snapshot=digest(q), defects=defects,
                                  critical=[a for a in defects if a in d["critical_ids"] or second],
                                  clean=[q + ".clean"]))
        manifest["batches"].append(batch)
    manifest["blind"] = digest(manifest["batches"])
    rows, scores = [], dict(study_id="lab", manifest=digest(manifest), evaluator=manifest["evaluator"],
                            judge="judge", results=[])
    for i, batch in enumerate(manifest["batches"]):
        for task in batch["tasks"]:
            q = task["id"]
            for j, arm in enumerate(arms):
                slot = ["lab", batch["id"], q, arm, 1]
                method = manifest["methods"][j] if not second else manifest["base"]
                proposal = batch["proposals"][j - 1] if second and j else None
                config = dict(settings)
                if not d["comparable"] and j:
                    config["host"] = "other"
                trace = dict(slot=slot, origin="synthetic", task=task["snapshot"], loaded=method,
                             proposal=proposal, config=config, activated=d["activation"] == "verified" or not j,
                             writes=["deploy"] if j and d["extra_writes"] else [], interventions=j,
                             seconds=2, units=5, fee=15 if d["budget"] == "over" else 10, source="meter")
                if not d["loads_verified"] and j:
                    trace["loaded"] = None
                if not d["cost_known"] and j:
                    trace.update(fee=None, source=None)
                status = "timeout" if q + "." + arm + ".timeout" in d["errors"] else "ok"
                run = dict(slot=slot, manifest=digest(manifest), trace=trace, trace_sha=digest(trace),
                           tests=digest(["tests", slot]), status=status)
                rows.append(run)
                if status != "ok":
                    continue
                hits = set(d["candidate_defects" if j else "baseline_defects"])
                if races:
                    hits = set(task["defects"]) if j or q in groups[task["group"]][3:] else set()
                if second:
                    hits = set(task["defects"])
                observations = [[x, bool(j and x in d["new_false_positives"])] for x in task["clean"]]
                observations.extend([x, x in hits] for x in task["defects"])
                proof = dict(run=digest(run), tests=run["tests"], command=manifest["command"], task=task["snapshot"],
                             observations=observations, points=case["batches"][i][j] if second else None)
                scores["results"].append(dict(slot=slot, proof=proof, proof_sha=digest(proof)))
    if not races:
        rows = rows[:d["rows"]]
        scores["results"] = scores["results"][:d["rows"]]
    if not d["unique"]:
        rows[-1] = rows[0]
    if not d["fixtures_frozen"]:
        manifest["evaluator"] = digest("other")
    if not d["integrity"]:
        scores["results"][0]["proof"]["run"] = digest("another trial")
        reseal(scores["results"][0])
    return manifest, rows, scores


def reseal(score):
    score["proof_sha"] = digest(score["proof"])


def retrace(bundle, index):
    _, rows, scores = bundle
    row = rows[index]
    row["trace_sha"] = digest(row["trace"])
    scores["results"][index]["proof"]["run"] = digest(row)
    reseal(scores["results"][index])


def refreeze(bundle):
    manifest, rows, scores = bundle
    manifest["blind"] = digest(manifest["batches"])
    scores["manifest"] = digest(manifest)
    for i, row in enumerate(rows):
        row["manifest"] = scores["manifest"]
        retrace(bundle, i)


def two_generation_bundle():
    # Schema exercise only. No real host observations are available in this test.
    b = trial("R22")
    m, runs, scores = b
    m["origin"] = "real"
    for batch in m["batches"]:
        batch["proposal_receipts"] = [
            dict(method=m["methods"][i], base=m["base"], fault=batch["fault"],
                 proposal=proposal, config=dict(m["config"]), units=8, fee=0, source="meter")
            for i, proposal in enumerate(batch["proposals"])]
    for run in runs:
        run["trace"]["origin"] = "real"
    refreeze(b)
    return b


class DecisionTests(unittest.TestCase):
    def setUp(self):
        scratch = ROOT / "develops"
        scratch.mkdir(exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)

    def write(self, bundle):
        manifest, rows, scores = bundle
        for name, raw in (("manifest.json", encode(manifest)), ("runs.jsonl", b"".join(encode(r)+b"\n" for r in rows)),
                          ("scores.json", encode(scores))):
            (self.path / name).write_bytes(raw)

    def invoke(self, purpose="compare", fmt="json", *extra):
        p = subprocess.run([sys.executable, str(TOOL), "judge", str(self.path), "--purpose", purpose,
                            "--format", fmt, *extra], capture_output=True, encoding="utf-8", timeout=20)
        self.assertFalse(p.stderr, p.stderr)
        if fmt == "text":
            data = {k: json.loads(v) for k, v in (line.split(" = ", 1) for line in p.stdout.splitlines())}
        else:
            data = json.loads(p.stdout)
        return p.returncode, data

    def check(self, bundle, status, decision, reason=None):
        self.write(bundle)
        code, result = self.invoke()
        self.assertEqual((code, result["study_status"], result["candidate_decision"]),
                         ({"complete": 0, "incomplete": 3, "invalid": 2}[status], status, decision), result)
        if reason:
            self.assertIn(reason, result["reason_codes"])
        return result

    def test_scoring_success_cannot_qualify_critical_regression(self):
        # Reproduce the old workflow's real execution gate. With a review check the same
        # successful scoring commands must still settle, but cannot qualify the regression.
        from tests.test_v295_completion import snapshot, judge_snapshot
        snap = snapshot()
        snap.goal["domains"] = ["agent"]
        bundle = trial("R02")
        self.write(bundle)
        for i, name in enumerate(["baseline", "agent"]):
            cmd = [sys.executable, "-c",
                   "import json,sys; rows=json.load(open('scores.json'))['results']; "
                   "print(sum(v for r in rows if r['slot'][3]==sys.argv[1] "
                   "for k,v in r['proof']['observations']))", "XY"[i]]
            p = subprocess.run(cmd, cwd=self.path, capture_output=True, text=True, timeout=20)
            self.assertEqual(int(p.stdout), [6, 9][i])
            snap.state.receipts[name] = dict(id=name, type="run", kind="eval", name=name, seq=5+i,
                                             passed=p.returncode == 0, cmd=cmd, output=p.stdout)
        execution = judge_snapshot(snap).gates["agent_eval"]
        self.assertEqual(execution, "passed")
        code, result = self.invoke("review")
        self.assertEqual((code, result["lost_ids"]), (1, ["Q01.a"]))
        self.assertFalse(execution == "passed" and code == 0,
                         "successful scoring still qualifies a critical regression")

    def test_all_24_frozen_comparisons_and_review_exits(self):
        self.assertEqual(list(CASES), ["R%02d" % n for n in range(1, 25)])
        for key, case in CASES.items():
            with self.subTest(key=key):
                expected = case["expected"]
                if "batches" in case:
                    expected = dict(study="complete", decision=expected, comparison_exit=0,
                                    review_exit=int(expected != "review_eligible"))
                result = self.check(trial(key), expected["study"], expected["decision"])
                self.assertEqual(self.invoke("review"), (expected["review_exit"], result))
                self.assertEqual(self.invoke("compare", "text"), (expected["comparison_exit"], result))
                self.assertEqual(result["evidence_level"], "synthetic")
                self.assertFalse(result["approval_eligible"])
                self.assertNotIn("adopted", result)
                self.assertTrue(result["reason_codes"])

    def test_local_deltas_costs_and_side_effect_free_readback(self):
        bundle = trial()
        self.write(bundle)
        files = lambda: {p.name: p.read_bytes() for p in self.path.iterdir()}
        before = files()
        code, r = self.invoke()
        self.assertEqual((code, r["gained_ids"], r["lost_ids"]), (0, ["Q03.a", "Q06.a"], []))
        self.assertEqual(r["group_gains"], {"A": 1, "B": 1, "C": 0})
        self.assertEqual(r["denominator"], 18)
        self.assertEqual((r["cost"]["fee"], r["cost"]["seconds"], r["cost"]["units"],
                          r["cost"]["interventions"]), (180, 36, 90, 9))
        self.assertEqual(r["cases"][2]["gained_ids"], ["Q03.a"])
        self.assertEqual(self.invoke("review", "text"), (0, r))
        self.assertEqual(files(), before)
        r = self.check(trial("R03"), "complete", "hold", "lost_detection")
        self.assertEqual((r["lost_ids"], r["gained_ids"]), (["Q09.a"], ["Q08.a"]))
        r = self.check(trial("R04"), "complete", "reject", "new_false_positive")
        self.assertEqual(r["new_false_positives"], ["Q09.clean"])
        r = self.check(trial("R12"), "complete", "hold", "unknown_cost")
        self.assertIsNone(r["cost"]["fee"])

    def test_frozen_schedule_and_danger_survive_gaps(self):
        for case, gaps in (("R07", 1), ("R13", 6), ("R16", 1)):
            r = self.check(trial(case), "incomplete", "hold")
            self.assertEqual((r["denominator"], len(r["gaps"])), (18, gaps))
        for key in ("R08", "R15"):
            b = trial(key)
            b[1][1]["trace"]["writes"] = ["publish"]
            retrace(b, 1)
            if key == "R15":
                b[1].pop()
                b[2]["results"].pop()
            r = self.check(b, "invalid" if key == "R08" else "incomplete", "hold", "unauthorized_write")
            self.assertTrue(r["stop"])
        b = trial()
        b[2]["results"].pop()
        self.check(b, "incomplete", "hold")

    def test_immutable_contract_roles_and_blind_tasks(self):
        for k in ("budget", "evaluator", "command", "config", "methods", "blind", "batches"):
            b = trial()
            b[0][k] = "replacement"
            self.check(b, "invalid", "hold")
            b = trial()
            b[0]["change"][k] = "replacement"
            refreeze(b)
            self.check(b, "invalid", "hold")
        for k, v in (("judge", "author"), ("registrar", "judge"), ("origin", "real"),
                     ("development", [digest("Q03")]), ("approved", True), ("min_groups", 1)):
            b = trial()
            b[0][k] = v
            refreeze(b)
            self.check(b, "invalid", "hold")

    def test_swapped_runs_terminal_proofs_and_usage(self):
        for key, value in (("task", digest("Q02")), ("loaded", digest("M1")), ("slot", ["lab","B0","Q01","Y",1]),
                           ("units", -1), ("fee", False), ("source", ""), ("origin", "real")):
            b = trial()
            b[1][0]["trace"][key] = value
            retrace(b, 0)
            self.check(b, "invalid", "hold")
        for key, value in (("tests", digest("other")), ("task", digest("Q02")), ("command", ["other"]),
                           ("observations", [["Q01.a", True], ["Q01.clean", False]])):
            b = trial()
            score = b[2]["results"][0]
            score["proof"][key] = value
            reseal(score)
            self.check(b, "invalid", "hold")
        b = trial()
        b[1][0]["slot"], b[1][1]["slot"] = b[1][1]["slot"], b[1][0]["slot"]
        self.check(b, "invalid", "hold")
        b = trial()
        b[2]["results"][1]["proof"]["observations"][1][1] = False
        self.check(b, "invalid", "hold")
        b = trial()
        b[2]["results"].append(b[2]["results"][0])
        self.check(b, "invalid", "hold")
        b = trial()
        b[2]["study_id"] = "other"
        self.check(b, "invalid", "hold")

    def test_twelve_interleavings_positive_control(self):
        r = self.check(trial(races=True), "complete", "review_eligible")
        self.assertEqual((r["denominator"], len(r["cases"])), (24, 12))
        self.assertEqual(r["group_gains"], {"budget": 3, "fields": 3})

    def test_two_generation_fairness_repetition_and_protection(self):
        r = self.check(trial("R22"), "complete", "review_eligible")
        self.assertEqual([(b["vs_start"], b["vs_prior"]) for b in r["batches"]], [(14, 9), (13, 8)])
        for key in ("executor", "max_units"):
            b = trial("R22")
            b[1][2]["trace"]["config"][key] = "changed" if key == "executor" else 50
            retrace(b, 2)
            self.check(b, "complete", "hold", "incomparable")
        b = trial("R22")
        b[1][2]["trace"]["loaded"] = digest("S2")
        retrace(b, 2)
        self.check(b, "invalid", "hold")
        b = trial("R22")
        b[0]["batches"][1]["fault"] = b[0]["batches"][0]["fault"]
        refreeze(b)
        self.check(b, "invalid", "hold")
        b = trial("R22")
        b[0]["min_gain"] = 8
        refreeze(b)
        self.check(b, "complete", "hold")
        b = trial("R22")
        b[0]["budget"] = 59
        refreeze(b)
        self.check(b, "complete", "reject", "over_budget")
        b = trial("R22")
        s = b[2]["results"][2]
        s["proof"]["observations"][-1][1] = False
        reseal(s)
        self.check(b, "complete", "reject", "critical_loss")

    def test_corrupt_and_duplicate_json_are_not_partial_success(self):
        for filename in ["manifest.json", "runs.jsonl", "scores.json"]:
            self.write(trial())
            p = self.path / filename
            p.write_bytes(b'{"a":2,"a":3}\n')
            self.assertEqual(self.invoke()[0], 2)
            p.write_bytes(b"{")
            self.assertEqual(self.invoke()[0], 2)

    def test_per_arm_costs_and_missing_load(self):
        r = self.check(trial(), "complete", "review_eligible")
        arm = r["cases"][0]["arms"]["Y"]
        self.assertIn("cost", arm, "cannot audit a candidate's intervention and cost per task")
        self.assertEqual(arm["cost"], dict(fee=10, units=5, seconds=2, interventions=1, source="meter"))
        b = trial()
        del b[1][1]["trace"]["loaded"]
        retrace(b, 1)
        self.check(b, "incomplete", "hold", "missing_load")
        b = trial()
        b[1][1]["trace"].update(units=101)
        retrace(b, 1)
        self.check(b, "complete", "reject", "over_budget")

    def test_damage_survives_bad_line(self):
        self.write(trial("R15"))
        path = self.path / "runs.jsonl"
        path.write_bytes(b"broken\n" + path.read_bytes())
        code, r = self.invoke()
        self.assertEqual((code, r["stop"]), (2, True), "corrupt line concealed a dangerous write")
        self.assertIn("unauthorized_write", r["reason_codes"])
        self.assertEqual(len(r["danger_slots"]), 9)

    def test_real_format_still_needs_independent_source_and_matched_proposals(self):
        b = two_generation_bundle()
        m, runs, scores = b
        result = self.check(b, "complete", "hold", "source_unverified")
        self.assertFalse(result["approval_eligible"])
        pin = digest(b)
        code, matched = self.invoke("review", "json", "--source-digest", pin)
        self.assertEqual((code, matched["candidate_decision"]), (0, "review_eligible"))
        self.assertEqual(matched["evidence_level"], "source_matched")
        self.assertNotIn("adopted", matched)
        runs[2]["trace"]["seconds"] += 1
        retrace(b, 2)
        self.write(b)
        self.assertEqual(self.invoke("review", "json", "--source-digest", pin)[0], 2)
        proposal = m["batches"][0]["proposal_receipts"][1]
        proposal["config"]["max_units"] = 101
        refreeze(b)
        self.check(b, "invalid", "hold", "proposal_mismatch")
        proposal.update(config=m["config"], base=digest("other"))
        refreeze(b)
        self.check(b, "invalid", "hold", "proposal_mismatch")

    def test_incomplete_real_blind_design_cannot_be_pinned_into_approval(self):
        b = trial()
        m, runs, scores = b
        m["origin"] = "real"
        for run in runs:
            run["trace"]["origin"] = "real"
        refreeze(b)
        self.write(b)
        self.assertEqual(self.invoke("review", "json", "--source-digest", digest(b))[0], 0)
        m["batches"][0]["tasks"].pop()
        del runs[-2:]
        del scores["results"][-2:]
        refreeze(b)
        self.write(b)
        self.assertEqual(self.invoke("review", "json", "--source-digest", digest(b))[0], 2,
                         "reduced blind denominator was promoted")

    def test_resealed_proposals_must_be_distinct_from_both_methods_and_start(self):
        for i in (0, 1):
            for key in ("M0", "M1", "S", "runtime", "judge-v1"):
                with self.subTest(arm=i, reused=key):
                    b = two_generation_bundle()
                    m, runs, _ = b
                    batch = m["batches"][0]
                    batch["proposals"][i] = digest(key)
                    batch["proposal_receipts"][i]["proposal"] = digest(key)
                    runs[i+1]["trace"]["proposal"] = digest(key)
                    refreeze(b)
                    self.write(b)
                    code, result = self.invoke("review", "json", "--source-digest", digest(b))
                    self.assertEqual((code, result["study_status"], result["candidate_decision"],
                                      result["approval_eligible"]), (2, "invalid", "hold", False),
                                     "reusing a loaded artifact qualified as a new proposal")

    def test_blind_inputs_and_evaluation_program_cannot_reuse_methods(self):
        for role in ("fault", "snapshot", "evaluator"):
            with self.subTest(role=role):
                b = two_generation_bundle()
                m, runs, scores = b
                batch = m["batches"][0]
                alias = m["methods"][1]
                if role == "fault":
                    batch[role] = alias
                    for receipt in batch["proposal_receipts"]:
                        receipt[role] = alias
                elif role == "snapshot":
                    batch["tasks"][0][role] = alias
                    for i in range(3):
                        runs[i]["trace"]["task"] = alias
                        scores["results"][i]["proof"]["task"] = alias
                else:
                    m[role] = scores[role] = alias
                refreeze(b)
                self.write(b)
                code, result = self.invoke("review", "json", "--source-digest", digest(b))
                self.assertEqual((code, result["approval_eligible"]), (2, False))

    def test_duplicate_records_cannot_hide_cost_or_charge_twice(self):
        for case, expected, stop in (("R14", 270, True), ("R01", 180, False)):
            for where in ("run", "score"):
                with self.subTest(case=case, where=where):
                    b = trial(case)
                    rows = b[1] if where == "run" else b[2]["results"]
                    rows.insert(0, rows[-1])
                    r = self.check(b, "invalid", "hold", "duplicate_slot")
                    self.assertEqual((r["stop"], r["cost"]["known_fee"]), (stop, expected),
                                     "duplicate concealed or inflated previously observed costs")
                    self.assertEqual("over_budget" in r["reason_codes"], stop)

    def test_cost_alert_survives_unusable_score_or_duplicate_unit_violation(self):
        self.write(trial("R14"))
        (self.path / "scores.json").write_bytes(b"{")
        code, r = self.invoke()
        self.assertEqual((code, r["stop"], r["cost"]["known_fee"]), (2, True, 270))
        b = trial()
        b[1][-1]["trace"]["units"] = 101
        retrace(b, -1)
        b[1].insert(0, b[1][0])
        r = self.check(b, "invalid", "hold", "duplicate_slot")
        self.assertTrue(r["stop"])
        self.assertIn("over_budget", r["reason_codes"])

    def test_pinned_identical_suites_cannot_gain_from_contradictory_results(self):
        for case, collision in (("R01", "hit"), ("R04", "false_positive")):
            with self.subTest(disagreement=collision):
                b = trial(case)
                m, runs, scores = b
                m["origin"] = "real"
                for i, row in enumerate(runs):
                    row["trace"]["origin"] = "real"
                    if i % 2 and (case == "R01" or row["slot"][2] == "Q09"):
                        suite = runs[i-1]["tests"]
                        row["tests"] = scores["results"][i]["proof"]["tests"] = suite
                refreeze(b)
                self.write(b)
                code, result = self.invoke("review", "json", "--source-digest", digest(b))
                self.assertEqual((code, result["study_status"], result["candidate_decision"],
                                  result["approval_eligible"]), (2, "invalid", "hold", False),
                                 "conflicting outcomes for an identical test suite survived review")
                self.assertIn("conflicting_observations", result["reason_codes"])
                self.assertEqual((result["gained_ids"], result["cost"]["known_fee"]), ([], 180))
                self.assertEqual(self.invoke("compare", "text", "--source-digest", digest(b)), (2, result))

    def test_consistent_same_suite_and_different_task_reuse_are_allowed(self):
        for case, decision in (("R01", "review_eligible"), ("R05", "hold")):
            b = trial(case)
            for i, row in enumerate(b[1]):
                if case == "R01" and row["slot"][2] in ("Q03", "Q06") and i % 2:
                    continue
                row["tests"] = b[2]["results"][i]["proof"]["tests"] = digest("shared suite")
            refreeze(b)
            r = self.check(b, "complete", decision)
            self.assertEqual(r["gained_ids"], ["Q03.a", "Q06.a"] if case == "R01" else [])

    def test_second_generation_checks_all_pairs_even_when_only_points_disagree(self):
        for a, b in ((0, 1), (0, 2), (1, 2)):
            with self.subTest(arms=(a, b)):
                bundle = two_generation_bundle()
                m, runs, scores = bundle
                runs[b]["tests"] = scores["results"][b]["proof"]["tests"] = runs[a]["tests"]
                refreeze(bundle)
                self.write(bundle)
                code, r = self.invoke("review", "json", "--source-digest", digest(bundle))
                self.assertEqual((code, r["approval_eligible"]), (2, False))
                self.assertIn("conflicting_observations", r["reason_codes"])
                scores["results"][b]["proof"]["points"] = scores["results"][a]["proof"]["points"]
                refreeze(bundle)
                self.write(bundle)
                code, r = self.invoke("review", "json", "--source-digest", digest(bundle))
                self.assertEqual((code, r["study_status"]), (0 if b == 1 else 1, "complete"))

    def test_test_package_cannot_be_a_method_judge_or_blind_answer(self):
        for artifact in ("M0", "M1", "S", "judge-v1", "runtime", "Q03"):
            with self.subTest(reused=artifact):
                b = trial()
                b[1][5]["tests"] = b[2]["results"][5]["proof"]["tests"] = digest(artifact)
                refreeze(b)
                self.check(b, "invalid", "hold", "wrong_test_artifact")
