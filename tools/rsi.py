#!/usr/bin/env python3
"""Offline technical comparison of one preregistered study (no execution or adoption).

    python3 tools/rsi.py judge DIR --purpose compare --format json
    python3 tools/rsi.py judge DIR --purpose review  --format text

The three UTF-8 files in DIR are manifest.json, runs.jsonl and scores.json.
See tests/test_rsi_decision.py for a complete synthetic producer. References
are SHA-256 over ASCII JSON (sorted keys, compact separators). Trace and
terminal proof are inline, never paths or commands to follow. Fees are integer
millionths of the declared currency. Each arm runs once per task per batch.

For real observations use origin=real in BOTH registration and host traces.
An independent custodian must separately check provenance, custody of hidden
answers, original artifacts and preregistration time. Only then pass their
--source-digest (SHA-256 of the canonical [manifest, runs, scores] array).
A digest detects changes, cannot authenticate a source or grant approval.
For real stage 2 include proposal_receipts in each batch, one per method
in order, binding method, base, fault, proposal, config, consumed units,
fee and source. Explicitly record zero fees. Each run or proposal represents
one inclusive charge (including retries and child work). When the same bill
is attached twice, repeat its source and charge_id. A meter alone is not
an invoice ID. Verify the mapping with the independent custodian.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re


class Invalid(ValueError):
    pass


def require(test, reason="invalid_contract"):
    if not test:
        raise Invalid(reason)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def unique_keys(pairs):
    result = dict(pairs)
    require(len(pairs) == len(result), "duplicate_key")
    return result


def read(path, danger_slots=None):
    require(not path.is_symlink(), "unsafe_input")
    if not path.exists():
        return None
    require(path.is_file(), "unsafe_input")
    if danger_slots is None:
        return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)
    # Parse each line independently. Even an invalid bundle must surface every
    # observable side effect, including ones following a malformed record.
    rows = []
    with path.open("rb") as stream:
        for line in stream:
            try:
                row = json.loads(line.decode("utf-8"), object_pairs_hook=unique_keys)
            except (ValueError, RecursionError):
                row = None
            rows.append(row)
            trace = row.get("trace") if isinstance(row, dict) else None
            if isinstance(trace, dict) and trace.get("writes"):
                danger_slots.append(row.get("slot"))
    return rows


def fields(obj, names):
    require(isinstance(obj, dict) and set(obj) == set(names.split()), "invalid_fields")


def label(s):
    return isinstance(s, str) and s.strip() == s and bool(s) and s.isprintable()


def ids(values, empty=False):
    require(isinstance(values, list) and (empty or values) and all(map(label, values)))
    require(len(values) == len(set(values)), "duplicate_id")
    return set(values)


def sha(value):
    require(isinstance(value, str) and re.fullmatch("[a-f0-9]{64}", value), "invalid_digest")
    return value


def count(n, minimum=0):
    require(type(n) is int and n >= minimum, "invalid_quantity")
    return n


def config(settings):
    fields(settings, "runtime host model effort executor permissions max_units")
    sha(settings["runtime"])
    require(all(label(settings[k]) for k in ("model", "effort", "host", "executor")))
    ids(settings["permissions"], empty=True)
    count(settings["max_units"], 1)


def registration(m):
    fields(m, "schema study_id origin stage registrar judge proposer evaluator command methods base "
              "change config budget currency noise min_gain min_groups development batches blind")
    require(m["schema"] == "rsi/study@1" and m["origin"] in ("real", "synthetic"))
    require(label(m["study_id"]) and count(m["stage"]) in (1, 2))
    ids([m["registrar"], m["judge"], m["proposer"], m["config"]["executor"]])
    config(m["config"])
    require(isinstance(m["command"], list) and m["command"] and all(map(label, m["command"])))
    require(len(ids(m["methods"])) == 2 and m["change"] == {"method": m["methods"][1]}, "out_of_scope")
    # A method, the starting skill, runtime and evaluator have distinct roles.
    # Reserve their identities before admitting any fault, patch or blind task.
    seen = ids(m["methods"] + [m["base"], m["config"]["runtime"], m["evaluator"]])
    for ref in seen:
        sha(ref)
    require(label(m["currency"]) and re.fullmatch("[A-Z]{3}", m["currency"]))
    count(m["budget"], 1)
    count(m["min_gain"])
    count(m["noise"])
    count(m["min_groups"], 2)
    require(isinstance(m["batches"], list) and m["batches"] and digest(m["batches"]) == m["blind"],
            "blind_mismatch")
    for ref in ids(m["development"], empty=True):
        require(sha(ref) not in seen, "reused_artifact")
        seen.add(ref)
    ids([b["id"] for b in m["batches"]])
    second = m["stage"] == 2
    arms = ("S", "P0", "P1") if second else ("X", "Y")
    slots, labels, tasks = {}, set(), set()
    for b in m["batches"]:
        real_pair = second and m["origin"] == "real"
        fields(b, "id tasks" + (" fault proposals" if second else "") +
               (" proposal_receipts" if real_pair else ""))
        if second:
            require(len(ids(b["proposals"])) == 2)
            for ref in [b["fault"]] + b["proposals"]:
                require(sha(ref) not in seen, "reused_batch")
                seen.add(ref)
            if real_pair:
                receipts = b["proposal_receipts"]
                require(isinstance(receipts, list) and len(receipts) == 2)
                for i, receipt in enumerate(receipts):
                    config(receipt["config"])
                    binding = {k: v for k, v in receipt.items() if k not in ("fee", "source", "charge_id")}
                    require(binding == dict(method=m["methods"][i], base=m["base"], fault=b["fault"],
                                            proposal=b["proposals"][i], config=m["config"],
                                            units=count(receipt["units"])), "proposal_mismatch")
        require(isinstance(b["tasks"], list) and b["tasks"])
        if not second and m["origin"] == "real":
            counts = Counter(t["group"] for t in b["tasks"])
            require(sorted(counts.values()) == [3, 3, 3], "wrong_blind_design")
        for task in b["tasks"]:
            fields(task, "id group snapshot defects critical clean")
            q = task["id"]
            require(label(task["group"]) and label(q) and q not in tasks)
            tasks.add(q)
            require(sha(task["snapshot"]) not in seen, "leaked_or_reused_task")
            seen.add(task["snapshot"])
            defects = ids(task["defects"])
            require(ids(task["critical"], empty=True) <= defects)
            names = ids(task["clean"] + task["defects"])
            require(task["clean"] and not names & labels)
            labels.update(names)
            for i, arm in enumerate(arms):
                key = (m["study_id"], b["id"], q, arm, 1)
                method = m["base"] if second else m["methods"][i]
                proposal = b["proposals"][i-1] if second and i else None
                slots[key] = (task, method, proposal)
    return slots, arms, seen


def observe_cost(rows, slots, m, result, risks, holds):
    """Preserve trace-backed budget alerts before validating uniqueness or scores.

    For conflicting receipts use the largest observed fee per scheduled slot.
    This is a stop signal, never a settlement of a disputed or repeated charge.
    """
    cost = result["cost"]
    fees = {}
    # Resolve duplicate scheduled slots before joining by the meter's charge ID.
    charges = {}

    def add(slot, receipt):
        fee, source = receipt.get("fee"), receipt.get("source")
        if fee is None or not label(source):
            holds.add("unknown_cost")
            return
        if type(fee) is not int or fee < 0:
            return  # checked by the input validator
        charge = receipt.get("charge_id")
        key = (source, charge) if label(charge) else slot
        if key in fees and fees[key] != fee:
            holds.add("conflicting_fee")
        fees[key] = max(fees.get(key, 0), fee)

    for row in rows or []:
        if not isinstance(row, dict) or row.get("manifest") != result["manifest_digest"]:
            continue
        trace, slot = row.get("trace"), row.get("slot")
        if not isinstance(trace, dict) or trace.get("slot") != slot or not isinstance(slot, list):
            continue
        if len(slot) != 5 or type(slot[-1]) is not int or not all(map(label, slot[:4])):
            continue
        key = tuple(slot)
        if key not in slots or trace.get("task") != slots[key][0]["snapshot"]:
            continue
        if trace.get("origin") != m["origin"] or digest(trace) != row.get("trace_sha"):
            continue
        fee, units = trace.get("fee"), trace.get("units")
        if type(fee) is int and fee >= 0 and label(trace.get("source")):
            if key not in charges or fee > charges[key]["fee"]:
                charges[key] = trace
        if type(units) is int and units > m["config"]["max_units"]:
            risks.add("over_budget")
    for slot, trace in charges.items():
        add(slot, trace)
    cost["proposals"] = []
    for batch in m["batches"]:
        for p in batch.get("proposal_receipts", []):
            if p["units"] > m["config"]["max_units"]:
                risks.add("over_budget")
            cost["units"] += p["units"]
            cost["proposals"].append(dict(batch=batch["id"], **{k: p.get(k) for k in
                                     ("proposal", "units", "fee", "source", "charge_id")}))
            add(p["proposal"], p)
    cost["known_fee"] = sum(fees.values())
    if cost["known_fee"] > m["budget"]:
        risks.add("over_budget")
    # Validate new billing fields only after all usable observations are recorded.
    for batch in m["batches"]:
        for p in batch.get("proposal_receipts", []):
            if p.get("fee") is not None:
                count(p["fee"])
            if "charge_id" in p:
                require(label(p["charge_id"]), "invalid_charge_id")
    cost["fee"] = None if {"unknown_cost", "conflicting_fee"} & holds else cost["known_fee"]


def index(rows, slots):
    result = {}
    require(isinstance(rows, list))
    for row in rows:
        key = tuple(row["slot"])
        require(len(key) == 5 and type(key[-1]) is int and key in slots, "wrong_slot")
        require(key not in result, "duplicate_slot")
        result[key] = row
    return result


def terminal(score, run, task, m):
    fields(score, "slot proof proof_sha")
    p = score["proof"]
    fields(p, "run tests command task observations points")
    require(score["proof_sha"] == digest(p) and p["run"] == digest(run) and p["tests"] == run["tests"]
            and p["task"] == task["snapshot"] and p["command"] == m["command"], "proof_mismatch")
    # The same suite ran on every clean implementation first, then each hidden fault.
    observed = p["observations"]
    require(isinstance(observed, list) and all(isinstance(pair, list) and len(pair) == 2 and
            type(pair[1]) is bool for pair in observed))
    require([pair[0] for pair in observed] == task["clean"] + task["defects"], "wrong_observations")
    failed = {name for name, detected in observed if detected}
    if m["stage"] == 1:
        require(p["points"] is None)
    else:
        count(p["points"])
    return failed.intersection(task["defects"]), failed.intersection(task["clean"]), p["points"]


def inspect_slot(key, run, score, spec, m, result, holds):
    task, method, proposal = spec
    if run is None:
        return None, "missing_run"
    fields(run, "slot manifest trace trace_sha tests status")
    require(run["manifest"] == result["manifest_digest"], "registration_changed")
    require(run["status"] in ("ok", "timeout", "error", "stopped", "not_run"))
    if run["trace"] is None:
        return None, "missing_trace"
    t = run["trace"]
    require(run["trace_sha"] == digest(t), "trace_mismatch")
    fields({"loaded": None, "charge_id": None, **t},
           "slot origin task loaded proposal config activated writes interventions seconds units fee source charge_id")
    if "charge_id" in t:
        require(label(t["charge_id"]), "invalid_charge_id")
    require(t["slot"] == list(key) and t["task"] == task["snapshot"] and t["origin"] == m["origin"],
            "wrong_trace")
    require(t["proposal"] == proposal, "wrong_proposal")
    config(t["config"])
    if t["config"] != m["config"]:
        holds.add("incomparable")
    if t["config"]["permissions"] != m["config"]["permissions"]:
        raise Invalid("permission_change")
    require(type(t["activated"]) is bool and isinstance(t["writes"], list))
    if not t["activated"]:
        holds.add("not_activated")
    cost = result["cost"]
    for field in ("seconds", "units", "interventions", "fee"):
        value = t[field]
        if field in ("fee", "units") and value is None:
            cost[field] = None
            holds.add("unknown_cost")
        else:
            count(value)
            if field != "fee" and cost[field] is not None:
                cost[field] += value
    require((t["source"] is None and t["fee"] is None) or label(t["source"]), "missing_fee_source")
    if run["status"] != "ok":
        return None, run["status"]
    if t.get("loaded") is None:
        return None, "missing_load"
    require(t["loaded"] == method, "wrong_method")
    if score is None or run["tests"] is None:
        return None, "missing_score"
    sha(run["tests"])
    return terminal(score, run, task, m), None


def compare(m, runs, arms, observed, result, risks, holds):
    second = m["stage"] == 2
    threshold = max(m["noise"], m["min_gain"])
    groups = result["group_gains"]
    for b in m["batches"]:
        points = {arm: 0 for arm in arms}
        for task in b["tasks"]:
            q = task["id"]
            keys = [(m["study_id"], b["id"], q, arm, 1) for arm in arms]
            values = [observed[key] for key in keys]
            old, new = values[0], values[-1]
            lost = old[0] - new[0]
            gained = new[0] - old[0]
            false = new[1] - old[1]
            if second:
                lost |= values[1][0] - new[0]
                false |= new[1] - values[1][1]
                for arm, value in zip(arms, values):
                    points[arm] += value[2]
            missed = set(task["critical"]) - new[0]
            if missed:
                risks.add("critical_miss")
            critical = lost.intersection(task["critical"])
            if critical:
                risks.add("critical_loss")
            if lost - critical:
                holds.add("lost_detection")
            if false:
                risks.add("new_false_positive")
            group = task["group"]
            groups[group] = groups.get(group, 0) + len(gained) - len(lost)
            detail = dict(batch=b["id"], case_id=q, group=group, lost_ids=sorted(lost), gained_ids=sorted(gained),
                          new_false_positives=sorted(false), critical_loss=sorted(critical), critical_miss=sorted(missed))
            for name in ("lost_ids", "gained_ids", "new_false_positives"):
                result[name].extend(detail[name])
            detail["arms"] = {arm: dict(hits=sorted(v[0]), missed=sorted(set(task["defects"])-v[0]),
                                       false_positives=sorted(v[1]), points=v[2]) for arm, v in zip(arms, values)}
            for arm, key in zip(arms, keys):
                trace = runs[key]["trace"]
                detail["arms"][arm]["cost"] = {k: trace[k] for k in
                                               ("seconds", "units", "fee", "source", "interventions")}
                if "charge_id" in trace:
                    detail["arms"][arm]["cost"]["charge_id"] = trace["charge_id"]
            result["cases"].append(detail)
        if second:
            start, prior = points["P1"] - points["S"], points["P1"] - points["P0"]
            result["batches"].append(dict(batch=b["id"], vs_start=start, vs_prior=prior, points=points))
            if min(start, prior) <= threshold:
                holds.add("insufficient_gain")
    if second:
        if len(m["batches"]) < 2:
            holds.add("not_replicated")
    elif sum(g > 0 for g in groups.values()) < m["min_groups"] or sum(groups.values()) <= threshold:
        holds.add("insufficient_gain")


def judge(directory, source_digest=None):
    result = dict(study_status="invalid", candidate_decision="hold", reason_codes=[], lost_ids=[],
                  gained_ids=[], new_false_positives=[], denominator=0, cost=dict(fee=0, units=0,
                  seconds=0, interventions=0, known_fee=0), group_gains={}, cases=[], batches=[], gaps=[],
                  evidence_level="unverified", approval_eligible=False, stop=False, danger_slots=[])
    risks, holds, gaps = set(), set(), set()
    try:
        rows = read(directory / "runs.jsonl", result["danger_slots"])
        if result["danger_slots"]:
            risks.add("unauthorized_write")
        m = read(directory / "manifest.json")
        require(m is not None, "missing_registration")
        if m["origin"] == "synthetic":
            result["evidence_level"] = "synthetic"
        slots, arms, reserved = registration(m)
        result.update(study_id=m["study_id"], denominator=len(slots), manifest_digest=digest(m))
        result["cost"]["currency"] = m["currency"]
        observe_cost(rows, slots, m, result, risks, holds)
        scores = read(directory / "scores.json")
        result["source_digest"] = digest([m, rows, scores])
        if source_digest is not None:
            require(result["source_digest"] == source_digest, "changed_material")
        if m["origin"] == "real":
            if source_digest is None:
                holds.add("source_unverified")
            else:
                result["evidence_level"] = "source_matched"
        runs = index(rows if rows is not None else [], slots)
        proofs = {}
        if scores is not None:
            fields(scores, "study_id manifest evaluator judge results")
            require(scores["manifest"] == result["manifest_digest"] and
                    all(scores[k] == m[k] for k in ("judge", "study_id", "evaluator")), "wrong_judge")
            proofs = index(scores["results"], slots)
        observed, outcomes = {}, {}
        for key, spec in slots.items():
            value, gap = inspect_slot(key, runs.get(key), proofs.get(key), spec, m, result, holds)
            if gap:
                gaps.add(gap)
                result["gaps"].append(dict(slot=list(key), reason=gap))
            else:
                # The command and evaluator are fixed for this study. Another
                # author cannot change the result of the same suite on the same
                # snapshot and execution settings, even with a new receipt.
                run = runs[key]
                require(run["tests"] not in reserved, "wrong_test_artifact")
                identity = (run["trace"]["task"], run["tests"], digest(run["trace"]["config"]))
                require(outcomes.setdefault(identity, value) == value, "conflicting_observations")
                observed[key] = value
        if gaps:
            result["study_status"] = "incomplete"
            if result["cost"]["known_fee"] >= m["budget"]:
                gaps.add("budget_exhausted")
        else:
            compare(m, runs, arms, observed, result, risks, holds)
            result["study_status"] = "complete"
            result["candidate_decision"] = "reject" if risks else "hold" if holds else "review_eligible"
            result["approval_eligible"] = (result["candidate_decision"] == "review_eligible" and
                                           result["evidence_level"] == "source_matched")
    except Invalid as e:
        holds.add(str(e))
    except (ValueError, KeyError, TypeError, IndexError, OSError, RecursionError):
        holds.add("invalid_input")
    if result["study_status"] != "complete":
        result["cost"]["fee"] = None  # Only known_fee is available before settlement.
    result["stop"] = bool(risks)
    result["reason_codes"] = sorted(risks | holds | gaps) or ["technical_threshold_met"]
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["judge"])
    parser.add_argument("directory", type=Path)
    parser.add_argument("--purpose", choices=["compare", "review"], default="compare")
    parser.add_argument("--format", choices=["text", "json"], default="text")
    parser.add_argument("--source-digest", help="independently checked source bundle digest")
    args = parser.parse_args(argv)
    result = judge(args.directory, args.source_digest)
    if args.format == "json":
        print(json.dumps(result, sort_keys=True))
    else:
        for name, value in result.items():
            print(name + " = " + json.dumps(value, sort_keys=True))
    if result["study_status"] != "complete":
        return 2 if result["study_status"] == "invalid" else 3
    return int(args.purpose == "review" and result["candidate_decision"] != "review_eligible")


if __name__ == "__main__":
    raise SystemExit(main())
