"""Opt-in delivery semantics on top of the frozen graph. No second task store."""
from __future__ import annotations

import json

from .graph_budget import digest
from .util import GTError, matches_any, sha256_file


def parent(state, task):
    group = state.tasks.get(task.parent) if task and task.parent else task
    return group if group and group.delivery_kind else None


def _checks(task):
    return {r for r in task.requirement_refs or [] if r.startswith("criterion:")}


def validate(active, rows):
    for group in active.values():
        if not group.delivery_kind:
            continue
        children = [t for t in active.values() if t.parent == group.id]
        checks = _checks(group)
        if (group.delivery_kind not in ("feature", "template") or group.kind != "review"
                or group.tdd or group.parent or not group.owner or not group.validator
                or group.owner.lower() == group.validator.lower() or not children or not checks
                or not group.exit_condition or group.exit_condition["required_receipt_types"] != ["review"]
                or set(group.scopes) != {s for t in children for s in t.scopes}):
            raise GTError("%s 需独立聚合审查、标准及子项范围并集。" % group.id)
        proved, implementations, validators = set(), set(), []
        for child in children:
            required = set(rows[child.id]["exit_condition"]["required_receipt_types"])
            if (not child.scopes or not child.validator or not child.owner or "review" not in required
                    or group.validator.lower() == child.owner.lower()):
                raise GTError("交付子项必须锁定范围、负责人和独立评审。")
            if child.kind == "review" and _checks(child):
                if ("evidence" not in required or child.tdd or not _checks(child) <= checks
                        or any(active[d].delivery_kind for d in child.deps)):
                    raise GTError("验证项须对应本父项标准及证据，依赖实际接入项。")
                proved.update(_checks(child))
                validators.append(child)
            else:
                if not required & {"tdd", "affected", "evidence"}:
                    raise GTError("接入项必须有执行证据。")
                implementations.add(child.id)
        if checks != proved or not implementations:
            raise GTError("每条标准必须有同父验证项和实际实现。")
        for check in validators:
            before, todo = set(), list(check.deps)
            while todo:
                key = todo.pop()
                if key not in before and active[key].parent == group.id:
                    before.add(key)
                    todo.extend(active[key].deps)
            if not implementations <= before:
                raise GTError("验证必须在本项所有实现之后。")
        if group.delivery_kind == "template":
            targets = [t for t in active.values() if group.id in t.deps]
            if (not targets or set(group.consumer_refs or []) != {"task:" + t.id for t in targets}
                    or any(not t.parent or active[t.parent].delivery_kind != "feature" for t in targets)):
                raise GTError("模板消费边必须双向指向实际接入子项。")


def _edges(state, group):
    return {(dep, t.id) for t in state.active_tasks() if t.parent == group.id for dep in t.deps
            if state.tasks[dep].delivery_kind == "template"}


def _deps(state, task):
    return ((state.plan.get("graph") or {}).get("tasks", {}).get(task.id) or {}).get("dependencies", [])


def stamp(state, task):
    """Bind just this dependency chain. Re-approval never revives an older consumer."""
    return digest([(key, state.graph_scope_digests.get(key),
                    state.tasks[key].reviews[-1]["seq"] if state.tasks[key].reviews else None)
                   for key in _deps(state, task)] + [(task.id, state.graph_scope_digests.get(task.id))])


def proof(state, task, name, result, root, excluded):
    """Check machine-readable observations inside the command log, before recording a pass."""
    try:
        if task.kind != "review" or name not in _checks(task):
            raise ValueError("验收项或标准不匹配")
        argv = result["cmd"]
        if ("-c" in argv or "-e" in argv or not any(path in argv and path not in excluded
                and matches_any(path, task.scopes) for path in state.delivery_files)):
            raise ValueError("请直接调用验证范围内的测试文件")
        lines = [line[12:] for line in result["_output"].splitlines() if line.startswith("GT_DELIVERY ")]
        if len(lines) != 1 or len(lines[0].encode()) > 16384:
            raise ValueError("须恰有一条不超过 16 KiB 的 GT_DELIVERY")
        obj = json.loads(lines[0])
        for key in ("positive", "negative"):
            row = obj[key]
            if (set(row) != {"input", "expected", "actual"} or row["input"] is None
                    or digest(row["expected"]) != digest(row["actual"])):
                raise ValueError("缺失断言输入或预期不符")
        if digest(obj["positive"]["input"]) == digest(obj["negative"]["input"]):
            raise ValueError("正反例不能使用相同输入")
        expected = _edges(state, parent(state, task))
        seen = set()
        for edge in obj["uses"]:
            ref = edge["template"], edge["consumer"]
            if ref in seen or ref not in expected:
                raise ValueError("消费入口不匹配")
            rel = edge["file"]
            path = root / rel
            producers = [t for t in state.active_tasks() if t.parent == ref[0] and t.kind != "review"]
            if (not path.is_file() or path.is_symlink() or path.resolve().relative_to(root.resolve()).as_posix() != rel
                    or rel in excluded or rel.startswith((".git/", ".goal-teams/"))
                    or not any(matches_any(rel, p.scopes) and not matches_any(rel, p.forbidden_scope or []) for p in producers)
                    or edge["sha256"] != sha256_file(path)):
                raise ValueError("缺失当前生产文件或实际版本不一致")
            seen.add(ref)
        if seen != expected:
            raise ValueError("未证明所有消费边")
        return {"delivery": obj}
    except (KeyError, TypeError, ValueError, OSError, AttributeError, RecursionError) as exc:
        return {"passed": False, "delivery_error": str(exc)}


def gaps(state, task):
    group = parent(state, task)
    if not group:
        return []
    graph = state.plan.get("graph") or {}
    if not state.plan["frozen"] or task.id not in graph.get("tasks", {}):
        return ["交付关系未冻结。"]
    if any(not state.tasks[d].complete for d in _deps(state, task)):
        return ["交付前驱未通过。"]
    if task is group:
        if any(not t.active for t in state.tasks.values() if t.parent == task.id):
            return ["必需交付项已取消。"]
        return []
    if not any(matches_any(path, task.scopes) and not matches_any(path, task.forbidden_scope or [])
               for path in getattr(state, "delivery_files", ())):
        return ["交付范围没有可验证的当前文件。"]
    receipts = [r for r in state.receipts.values() if r.get("task") == task.id and r.get("started")
                and r.get("graph_digest") == graph["sha256"] and r["id"] not in state.retired]
    signature = stamp(state, task)
    def current(r):
        return (r.get("delivery_stamp") == signature and not r.get("invalid")
                and (r.get("passed") is True or r.get("outcome") == "green_ok"))
    if task.kind == "review" and _checks(task):
        latest = {r.get("name"): r for r in receipts if r.get("kind") == "business"}
        return ["缺少当前正反例及采用证据 " + c for c in sorted(_checks(task))
                if c not in latest or not latest[c].get("delivery") or not current(latest[c])]
    required = graph["tasks"][task.id]["exit_condition"]["required_receipt_types"]
    by_kind = {r.get("kind") or r["type"]: r for r in receipts}
    if ("tdd" in required and not current(by_kind.get("tdd.green", {}))
            or "affected" in required and not current(by_kind.get("affected", {}))
            or not any(current(r) for r in by_kind.values())):
        return ["缺少当前实现和上游版本的执行证据。"]
    return []


def binding(state, task):
    return digest([stamp(state, task), [r["id"] for r in state.receipts_of(task.id)
                                       if r["id"] not in state.retired and r["type"] != "diff"]])


def annotate(state, live):
    root = live.project.work_tree
    files = set()
    scopes = [s for t in state.active_tasks() if t.parent and parent(state, t) for s in t.scopes]
    for rel in live.ids()[0]:
        if matches_any(rel, scopes) and not live.areas.artifact(rel):
            path = root / rel
            if (path.is_file() and not path.is_symlink()
                    and (root.resolve() / rel) == path.resolve()):
                files.add(rel)
    state.delivery_files = files
    graph = state.plan.get("graph") or {}
    for key in graph.get("topological_order", []):
        task = state.tasks.get(key)
        if not task or not task.active or not parent(state, task) or not task.complete:
            continue
        review = task.reviews[-1] if task.reviews else {}
        binds = review.get("binds") or {}
        task.stale = bool(review.get("self") or binds.get("graph_digest") != graph.get("sha256")
                          or binds.get("delivery") != binding(state, task) or gaps(state, task))


def summary(state):
    from .pm import progress
    rows = []
    for task in state.tasks.values():
        if not task.delivery_kind:
            continue
        row = {"id": task.id, "delivery_kind": task.delivery_kind,
               "status": "accepted" if task.complete else ("stale" if task.stale else task.state)}
        if task.delivery_kind == "template":
            row["consumers"] = []
            for ref in task.consumer_refs or []:
                consumer = state.tasks.get(ref.partition(":")[2])
                owner = parent(state, consumer)
                row["consumers"].append({"task": ref[5:], "accepted": bool(owner and owner.complete and consumer.complete)})
        rows.append(row)
    return dict(progress(rows), rows=rows)
