#!/usr/bin/env python3
"""Offline serial-outcome checks. Run: python3 tools/outcomes.py <synthetic CSV>.

The plan fixes one (stratum, horizon seconds) pair per assigned goal. Rows
supply elapsed end/availability times, independent first/final verdicts, human
minutes and (source, fee) charges in one currency. No imputation for missing
evidence. Do not add up overlapping parallel work with this serial calculator.
The screen can veto a claim, never approve one or switch a model.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path
from statistics import median


def number(x):
    return type(x) in (int, float) and math.isfinite(x) and x >= 0


def summarize(plan, rows):
    """Retain failures and missing slots. A late release does not undo on-time success."""
    by_id = {}
    rows = list(rows)
    for row in rows:
        key = row["id"]
        if key not in plan or key in by_id:
            raise ValueError("duplicate or unassigned goal")
        by_id[key] = row
    if not plan:
        raise ValueError("empty plan")
    times, fees, minutes, missing = [], {}, [], set()
    first = final = penalized = 0
    small, other = [], []
    for key, (bucket, horizon) in plan.items():
        if not number(horizon) or not horizon:
            raise ValueError("invalid horizon")
        row = by_id.get(key, {})
        end, release = row.get("end"), row.get("release")
        if type(row.get("first")) is not bool:
            missing.add("first_snapshot")
        if type(row.get("final")) is not bool or not number(end):
            missing.add("verdict")
        first += row.get("first") is True
        success = row.get("final") is True and number(end) and end <= horizon
        final += success
        if number(end) and number(release):
            elapsed = max(end, release)
            times.append(elapsed)
            (small if bucket in ("E1", "E2", "普通小修") else other).append(elapsed)
            penalized += elapsed if success else max(horizon, elapsed)
        else:
            missing.add("time")
        if number(row.get("minutes")):
            minutes.append(row["minutes"])
        if not row.get("charges"):
            missing.add("missing_cost")
        for source, fee in row.get("charges") or []:
            if (not isinstance(source, str) or not source.strip() or not number(fee)
                    or fees.setdefault(source, fee) != fee):
                missing.add("missing_cost")
    n = len(plan)
    seconds = sum(times) if len(times) == n else None
    fee = sum(fees.values()) if "missing_cost" not in missing else None
    if not seconds:
        missing.add("time")
    if len(minutes) != n:
        missing.add("missing_labor")
    return dict(assigned=n, delivered=final, first_rate=first / n, final_rate=final / n,
                seconds=seconds, seconds_per_success=seconds / final if seconds and final else None,
                per_hour=3600 * final / seconds if seconds and "verdict" not in missing else None,
                penalty_per_hour=3600 * final / penalized if seconds and penalized else None,
                p50=median(times) if seconds else None,
                small_p50=median(small) if small and seconds else None,
                other_p50=median(other) if other and seconds else None,
                p95=sorted(times)[math.ceil(n * .95) - 1] if seconds else None,
                fee=fee, fee_per_success=fee / final if fee is not None and final else None,
                minutes_per_success=sum(minutes) / final if final and len(minutes) == n else None,
                critical=any(row.get("critical") is True for row in rows), missing=sorted(missing))


def compare(plan, baseline, candidate, mode, lower=None, calibration=None):
    """A single paired screen. Lower bounds are signed changes, not ratios.

    Statistical design, blind judgments and per-batch confidence intervals
    require independent evidence outside this diagnostic. Never pool batches.
    """
    if mode not in ("base", "overall", "speed", "quality"):
        raise ValueError("unknown comparison")
    a, b = summarize(plan, baseline), summarize(plan, candidate)
    holds = set(a["missing"] + b["missing"])
    rejected = set()
    def change(key):
        return b[key] / a[key] - 1 if a[key] and b[key] is not None else None
    speed = change("per_hour")
    quality = b["first_rate"] - a["first_rate"]
    if not a["delivered"]:
        holds.add("zero_baseline")
    if not b["delivered"] and "verdict" not in b["missing"]:
        rejected.add("zero_delivery")
    for key, margin in (("small_p50", .05), ("p95", .10),
                        ("fee_per_success", .10), ("minutes_per_success", .10)):
        if a[key] is not None and b[key] is not None and b[key] > a[key] * (1 + margin):
            holds.add(key)
    if mode == "base":
        if quality < 0 or b["delivered"] < a["delivered"]:
            holds.add("daily_quality")
        for key in ("seconds_per_success", "other_p50"):
            if (change(key) or 0) > .10 + 1e-12:
                holds.add(key)
        holds.add("needs_host_evidence")
    else:
        lower = lower or {}
        def bound(key, point, threshold, inclusive=False):
            value = lower.get(key)
            if (point is None or type(value) not in (int, float) or not math.isfinite(value)
                    or value >= point - 1e-12 or value < threshold or (not inclusive and value == threshold)):
                holds.add(key + "_bound")

        bound("final", b["final_rate"] - a["final_rate"], -.02, True)
        if mode == "quality":
            bound("throughput", speed, 1 / 1.10 - 1, True)
        else:
            if speed is not None and speed < .20 - 1e-12:
                rejected.add("throughput_target")
            bound("throughput", speed, 0)
        if mode == "speed":
            if quality < -.02 - 1e-12 and "first_snapshot" not in holds:
                rejected.add("first_regression")
            bound("first", quality, -.02, True)
        elif "first_snapshot" not in holds:
            if not number(calibration) or calibration > 1:
                holds.add("missing_calibration")
            elif calibration > .90:
                error = 1 - a["first_rate"]
                if calibration > .98 or error < .02 - 1e-12 or quality < max(.02, error * .25) - 1e-12:
                    rejected.add("high_baseline")
                bound("error_reduction", quality / error if error else None, 0)
            elif quality < .10 - 1e-12:
                rejected.add("first_target")
            bound("first", quality, 0)
    decision = ("stop" if a["critical"] or b["critical"] else "reject" if rejected
                else "hold" if holds else "review_only")
    return dict(baseline=a, candidate=b, mode=mode, decision=decision, reasons=sorted(holds | rejected),
                throughput_change=speed, first_change=quality,
                penalty_diagnostic=change("penalty_per_hour"), approval_eligible=False)


def replay(source):
    """Read synthetic paired controls. Only assignment, timing and outcome data are available."""
    scenarios = {}
    with io.StringIO(source.decode("utf-8-sig")) as stream:
        records = csv.reader(stream)
        next(records)
        count = 0
        for origin, case, arm, key, bucket, h, seconds, penalty, first, final in records:
            if origin != "纯构造，非实测" or first not in ("0", "1") or final not in ("0", "1"):
                raise ValueError("expected synthetic binary outcomes")
            horizon, elapsed = float(h), float(seconds)
            if not number(elapsed) or float(penalty) != (elapsed if final == "1" else max(horizon, elapsed)):
                raise ValueError("invalid timing control")
            plan, groups = scenarios.setdefault(case, ({}, {}))
            if plan.setdefault(key, (bucket, horizon)) != (bucket, horizon):
                raise ValueError("mismatched pair")
            groups.setdefault(arm, []).append(dict(id=key, first=first == "1", final=final == "1",
                                                   end=elapsed, release=elapsed))
            count += 1
    data = {}
    for case, (plan, groups) in scenarios.items():
        if set(groups) not in ({"A", "B"}, {"A", "B", "D"}) or any(len(v) != len(plan) for v in groups.values()):
            raise ValueError("missing arm or unpaired slots")
        pairs = [("A", "B", "base" if "Q60" in case else "speed")]
        if "D" in groups:
            pairs = [("A", "D", "overall"), ("B", "D", "speed")]
        data[case] = {f"{x}_vs_{y}": compare(plan, groups[y], groups[x], mode)
                      for y, x, mode in pairs}
    return dict(origin="synthetic", rows=count, sha256=hashlib.sha256(source).hexdigest(),
                approval_eligible=False, comparisons=data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    print(json.dumps(replay(parser.parse_args().csv.read_bytes()), indent=2, ensure_ascii=False, allow_nan=False))
