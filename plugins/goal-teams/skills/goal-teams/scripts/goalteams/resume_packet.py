"""Bounded model continuation; the full user-facing resume projection is never a prompt."""
from __future__ import annotations

from . import graph_contract
from .util import EXIT, GTError, canonical_json, now_iso, sha256_text

LIMIT = 12000


def bounded(header, body, context_tokens=None):
    """Never split a constraint, UTF-8 sequence or serialized object to fit."""
    text = header + canonical_json(body)
    size = len(text.encode("utf-8"))
    limit = min(LIMIT, context_tokens * 4) if context_tokens is not None else LIMIT
    if size > limit:
        raise GTError("续接必需信息 %d B 超出 %d B；请缩小当前任务或核对 gt resume。" % (size, limit),
                      code=EXIT.blocked)
    return text


def _compact(records, fields):
    return [{k: row[k] for k in fields if k in row} for row in records]


def _restricted(limit, host):
    # A headless entry has no verified provider/model or isolation attestation.
    return (limit.get("exclusive") or limit.get("requires_actual") or limit.get("model") or limit.get("provider")
            or limit.get("pause") or any(not r.get("preference") or r.get("exclusive") or r.get("requires_actual")
                                         or r.get("require_member")
                                         for r in limit.get("constraints", []))
            or limit.get("deadline_at") and now_iso() >= limit["deadline_at"]
            or limit.get("host") not in (None, host)
            or set(limit.get("deny", [])) & {"*", "dispatch", "loop", "run"})


def _target(state, rows, constraints, host, attempts):
    ready = set(graph_contract.ready_tasks(state, rows))
    last = state.loop_next[-1] if state.loop_next else {}
    stalled = {k for k in last.get("stalled_tasks", []) if
               last.get("attempts", {}).get(k) == attempts.get(k)}
    tasks = [t for t in state.active_tasks() if t.id in ready - stalled
             and not _restricted(constraints.get(t.id, {}), host)]
    if (ready and not tasks) or _restricted(constraints.get("@goal", {}), host):
        raise GTError("当前宿主无法证明满足受管约束，或该项已停滞。请先核对授权与依据。", code=EXIT.blocked)
    return min(tasks, default=None, key=lambda t: (t.priority, t.created_seq))


def make(state, project, result, header, rounds_used, launch, attempts=None):
    """Return the complete controlled prompt and its matching, non-sensitive reservation metadata."""
    rows = graph_contract.readiness(state)
    constraints = getattr(state, "dispatch_constraints", {})
    task = _target(state, rows, constraints, launch["host"], attempts or {})
    goal = state.goal
    graph = state.plan.get("graph") or {}
    lease = state.lease or {}
    key = task.id if task else "@goal"
    relevant = {k: v for k, v in constraints.items() if k in ("@goal", key)}
    deadline = min((c["deadline_at"] for c in [lease, *relevant.values()] if c.get("deadline_at")), default=None)
    receipts = [r for r in state.receipts.values() if r.get("task") in (None, key)
                and not r.get("late") and not r.get("invalid")]
    failures = [r for r in receipts if r.get("outcome") != "red_verified" and
                (r.get("passed") is False or r.get("type") == "tdd.green" and r.get("outcome") != "green_ok")]
    # First failure and latest failure retain traceable ids. Raw commands, model text and logs stay local.
    failed = list(dict.fromkeys(r["id"] for r in failures))
    data = {
        "goal": {"id": goal["id"], "seq": state.goal_seq, "title": goal["title"],
                 "criteria": _compact(goal.get("criteria", []), ("id", "text")),
                 "baseline": (goal.get("baseline") or {}).get("head")},
        "project": lease.get("project_id"), "workspace": str(project.work_tree.resolve()),
        "graph": graph.get("sha256"), "revision": state.plan["revision"],
        "epoch": lease.get("epoch"), "host": launch["host"], "round": state.round,
        "deadline": deadline, "holder": lease.get("pid"), "budget": lease.get("budget"), "used_rounds": rounds_used,
        "constraints": relevant, "allowed_tools": state.control.get("tools"),
        "auth": _compact(state.auth, ("actions", "scope", "expires", "repo")),
        "external": _compact((op for op in state.operations.values() if op.get("state") not in
                              ("confirmed", "withdrawn")), ("id", "action", "state")),
        "dispatches": _compact((d for d in getattr(state, "dispatches", {}).values()
                                 if d.get("task") in (key, "@goal") and d.get("state") in
                                 ("claimed", "sending", "submitted", "accepted", "running", "unknown", "stopping")), ("id", "task", "state")),
        "first_failure": failed[0] if failed else None, "latest_failure": failed[-1] if failed else None,
        "flaky": [[f["id"], p["id"]] for f, p in state.flaky() if f.get("task") in (None, key)
                   and not f.get("late") and not p.get("late")],
        "unresolved": [r["id"] for r in state.open_failures() if r.get("task") in (None, key)],
        "retired": [r["id"] for r in receipts if r["id"] in state.retired],
        "rejected_reviews": [r.get("seq") for r in (task.reviews if task else state.goal_reviews)
                             if r.get("verdict") == "fail"],
        "status": result.status, "snapshot": result.snapshot_ref,
        "next": "仅核对当前目标缺口，未获具体授权不可写入。",
    }
    tokens = None
    if task:
        contract = graph["tasks"][key]
        tokens = contract["budget"]["context_tokens"]
        red = state.open_red(key)
        data.update(task=key, parent=task.parent, kind=getattr(task, "delivery_kind", None),
                    title=task.title, scopes=task.scopes, forbidden=contract["forbidden_scope"],
                    upstream=contract["dependencies"], accept=task.accept, exit=task.exit,
                    exit_condition=contract["exit_condition"], remaining=rows[key]["remaining"],
                    red=red["id"] if red else None, next=rows[key]["allowed_actions"])
    text = bounded(header, data, tokens)
    size = len(text.encode("utf-8"))
    return text, {"task": key, "bytes": size, "estimated_tokens": (size + 3) // 4,
                  "payload_sha256": sha256_text(text), "launch": launch, "deadline_at": deadline, "revision": data["revision"]}
