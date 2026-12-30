"""Consumer-backed exact task sets and bounded DAG admission for the project ledger.

Retains predecessor task-plan invariants, not its generation or host runtime. Hashes
bind local facts; they do not authenticate reviewers or external acceptance.
"""
from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional, Tuple

from . import graph_budget
from .util import GTError, EXIT, normalize_scope, matches_any


def _refs(value: Any, default: List[str], label: str) -> List[str]:
    values = default if value is None else value
    if not isinstance(values, list) or not values or any(not isinstance(v, str) or not v.strip() for v in values):
        raise GTError("%s 必须包含当前引用，不能留空。" % label)
    if len(values) != len(set(values)):
        raise GTError("%s 含重复引用。" % label)
    return sorted(values)


RELEASE_STAGES = ("prepublish", "release_readback", "install_readback", "postpublish_audit")


def validate_release_stages(state: Any) -> None:
    goal = state.goal or {}
    stages = {}
    active = {task.id: task for task in state.active_tasks()}
    for task in state.tasks.values():
        stage = task.release_stage
        if stage not in RELEASE_STAGES:
            raise GTError("任务 %s release_stage 无效。" % task.id)
        if stage == "prepublish":
            continue
        if goal.get("phase") != "release" and not (goal.get("flags") or {}).get("release"):
            raise GTError("后置任务只允许在 release 目标。")
        if not task.active:
            raise GTError("不能取消已登记的发布后置任务。")
        if stage in stages:
            raise GTError("每个发布后置角色只允许一个任务。")
        stages[stage] = task.id
        expected_kind = "review" if stage == "postpublish_audit" else "ops"
        required = (task.exit_condition or {}).get("required_receipt_types") or []
        if (task.kind != expected_kind or task.tdd or not task.owner or not task.validator
                or not task.deps or "review" not in required
                or (expected_kind == "ops" and "evidence" not in required)):
            raise GTError("后置任务 %s 必须为专用 ops/review、独立评审及显式退出回执，不能包含实现/TDD。" % task.id)
    if not stages:
        return
    if any(not t.active for t in state.tasks.values()):
        raise GTError("有已取消任务的目标不能加入分阶段发布以缩小原门禁。")
    for task in active.values():
        deps = set(task.deps) | {t.id for t in active.values() if t.parent == task.id}
        if task.release_stage == "prepublish":
            if any(active[d].release_stage != "prepublish" for d in deps if d in active):
                raise GTError("发布前任务不能依赖发布后置任务。")
        elif task.parent or any(t.parent == task.id for t in active.values()):
            raise GTError("发布后置任务不能作为父子聚合任务。")
    pre = {t.id for t in active.values() if t.release_stage == "prepublish"}
    pub = stages.get("release_readback")
    if not pub or not pre:
        raise GTError("发布后置链需要 release_readback 及显式发布前依赖。")
    # Cover every active preparation node, including aggregate children, not merely one predecessor.
    reached = set()
    pending = list(active[pub].deps)
    while pending:
        dep = pending.pop()
        if dep not in active or dep in reached:
            continue
        reached.add(dep)
        pending.extend(active[dep].deps)
        pending.extend(t.id for t in active.values() if t.parent == dep)
    if not pre <= reached:
        raise GTError("release_readback 缺少全部发布前依赖闭包：%s。" % ", ".join(sorted(pre - reached)))
    ins = stages.get("install_readback")
    audit = stages.get("postpublish_audit")
    if ins and pub not in active[ins].deps:
        raise GTError("install_readback 必须依赖 release_readback。")
    if audit and not ({pub} | ({ins} if ins else set())) <= set(active[audit].deps):
        raise GTError("postpublish_audit 必须依赖发布及已声明安装回读。")


def compile_state(state: Any) -> Dict[str, Any]:
    validate_release_stages(state)
    stages = {t.release_stage for t in state.active_tasks()}
    if stages - {"prepublish"} and "postpublish_audit" not in stages:
        raise GTError("分阶段发布计划必须登记最终独立审计。")
    goal = state.goal or {}
    if not goal.get("id") or not str(goal.get("title") or "").strip():
        raise GTError("任务图缺少当前目标及其请求。")
    active = {t.id: t for t in state.active_tasks()}
    if not active:
        raise GTError("任务图没有 active 任务。")
    criteria = {c["id"] for c in goal.get("criteria", [])}
    tasks = {}
    for task_id in sorted(active):
        task = active[task_id]
        consumers = _refs(task.consumer_refs, ["goal:" + goal["id"]], "consumer_refs")
        requirements = _refs(task.requirement_refs, ["goal:" + goal["id"]], "requirement_refs")
        for ref in consumers + requirements:
            prefix, _, key = ref.partition(":")
            valid = (prefix == "goal" and key == goal["id"]) or (prefix == "criterion" and key in criteria) or (prefix == "task" and key in active)
            if not valid:
                raise GTError("任务 %s 引用了不存在的当前消费者/需求：%s。" % (task_id, ref))
        dependencies = list(task.deps)
        children = [t.id for t in active.values() if t.parent == task_id]
        if len(dependencies) != len(set(dependencies)) or set(dependencies) - set(active):
            raise GTError("任务 %s 的依赖重复、不存在或已取消。" % task_id)
        if task.parent and task.parent not in active:
            raise GTError("任务 %s 的父任务不存在或已取消。" % task_id)
        if task.parent and active[task.parent].parent:
            raise GTError("只支持两层：%s 的父任务 %s 已经是子任务。" % (task_id, task.parent))
        if task.owner and task.owner == task.validator:
            raise GTError("任务负责人和验证人不能相同。")
        forbidden = task.forbidden_scope or []
        if not isinstance(forbidden, list) or any(not isinstance(p, str) for p in forbidden):
            raise GTError("forbidden_scope 必须是路径列表。")
        forbidden = sorted(set(normalize_scope(p) for p in forbidden))
        # Only a declared aggregate whose full scope is delegated gets the review default.
        # The live completion collector still checks whether the parent has its own changes.
        child_scopes = {scope for child in children for scope in active[child].scopes}
        aggregate = bool(children and task.scopes and not task.tdd and set(task.scopes) <= child_scopes)
        condition = task.exit_condition or {"required_receipt_types": ["evidence" if task.kind in ("code", "test") and not aggregate else "review"],
                                             "on_budget_exhaustion": "blocked"}
        if not isinstance(condition, dict) or set(condition) != {"required_receipt_types", "on_budget_exhaustion"}:
            raise GTError("exit_condition 必须包含 required_receipt_types 和 on_budget_exhaustion。")
        receipt_types = condition["required_receipt_types"]
        allowed = {"evidence", "review", "tdd", "affected"}
        if not isinstance(receipt_types, list) or not receipt_types or len(set(receipt_types)) != len(receipt_types) or not set(receipt_types) <= allowed:
            raise GTError("退出条件需要受支持且不重复的回执类型。")
        if condition["on_budget_exhaustion"] not in ("blocked", "replan"):
            raise GTError("预算耗尽只能 blocked 或 replan。")
        tasks[task_id] = {"spec": copy.deepcopy(task.spec()), "requirement_refs": requirements,
                          "consumer_refs": consumers, "consumer_assurance": "declared_current_goal" if task.consumer_refs is None else "declared_reference",
                          "dependencies": sorted(set(dependencies + children)), "scope_allowlist": sorted(task.scopes),
                          "forbidden_scope": forbidden, "budget": graph_budget.limits(task.budget),
                          "budget_source": "explicit" if isinstance(task.budget, dict) else "finite_policy_default",
                          "exit_source": "explicit" if task.exit_condition else ("aggregate_review_default" if aggregate else "kind_default"),
                          "exit_condition": copy.deepcopy(condition)}
    if any(t.delivery_kind for t in active.values()):
        from . import delivery
        delivery.validate(active, tasks)
    pending = {key: set(row["dependencies"]) for key, row in tasks.items()}
    layers, order = [], []
    while pending:
        layer = sorted(k for k, deps in pending.items() if not deps)
        if not layer:
            raise GTError("任务图依赖成环。")
        layers.append(layer)
        order.extend(layer)
        for key in layer:
            del pending[key]
        for deps in pending.values():
            deps.difference_update(layer)
    lengths = {}
    for key in order:
        lengths[key] = tasks[key]["budget"]["work_units"] + max((lengths[d] for d in tasks[key]["dependencies"]), default=0)
    identity = {k: copy.deepcopy(goal.get(k)) for k in ("id", "title", "mode", "impact", "criteria")}
    result = {"schema": "goal-teams/task-graph@1", "goal": identity, "plan_revision": state.plan["revision"],
              "task_ids": sorted(tasks), "tasks": tasks, "topological_order": order, "ready_layers": layers,
              "maximum_parallel_width": max(map(len, layers)),
              "total_budget_wu": sum(t["budget"]["work_units"] for t in tasks.values()),
              "critical_path_wu": max(lengths.values())}
    result["sha256"] = graph_budget.digest(result)
    return result


def structural_problems(state: Any) -> List[str]:
    if not state.active_tasks():
        return []  # the ordinary completion contract reports no tasks
    try:
        expected = compile_state(state)
        if state.plan.get("graph") != expected:
            return ["任务图未冻结或已漂移：需要对当前 TaskExactSet 重新编译。"]
        return list(graph_budget.status(state)["errors"])
    except (GTError, ValueError, TypeError, KeyError) as exc:
        return ["任务图/预算无效：%s" % exc]


def _exit_query(state: Any):
    """One cache per query. A local predecessor check cannot prove final-tree freshness."""
    cache = {}

    def lookup(task, dependency=False):
        key = (task.id, dependency)
        if key not in cache:
            cache[key] = _exit_problems(state, task, dependency, lookup)
        return cache[key]
    return lookup


def exit_problems(state: Any, task: Any, dependency: bool = False) -> List[str]:
    return _exit_query(state)(task, dependency)


def release_evidence(state: Any, receipt: Dict[str, Any]) -> bool:
    """A probe observes an intent. Only reconciliation can confirm it."""
    if receipt.get("kind") != "release":
        return True
    from .operations import UNSETTLED
    releases = [op for op in state.operations.values() if op.get("action") == "release"]
    if any(op.get("state") in UNSETTLED for op in releases):
        return False
    probe = receipt.get("release_probe")
    if probe:
        op = state.operations.get(probe) or {}
        if (op.get("action") != "release" or op.get("goal") != state.goal["id"]
                or op.get("state") != "confirmed"):
            return False

    def superseded(failed: Dict[str, Any]) -> bool:
        # A negative reconciliation survives unrelated confirmations and old observations.
        denied = (failed.get("history") or [{}])[-1].get("seq")
        if not denied or not failed.get("target"):
            return False
        for op in releases:
            if (op.get("state") != "confirmed" or op.get("goal") != state.goal["id"]
                    or op.get("target") != failed["target"] or op.get("seq", 0) <= denied
                    or op.get("idempotency") != "once" or (probe and op.get("id") != probe)):
                continue
            history = op.get("history") or []
            if (history and history[0].get("kind") == "dispatched"
                    and history[0].get("goal_seq") == state.goal_seq
                    and history[-1].get("verdict") == "confirmed"
                    and history[-1]["seq"] < receipt.get("started", 0)):
                return True
        return False

    return all(superseded(op) for op in releases if op.get("state") == "failed")


def can_rebind(state, task, review, history, scope):
    """A reviewer must name the original check. No implicit transfer across graphs."""
    ref = review.get("rebind")
    if (not ref or not scope or task.tdd or task.parent or task.delivery_kind
            or task.release_stage != "prepublish" or state.plan["graph"]["tasks"][task.id]["dependencies"]):
        return False
    from . import dispatch
    receipt = state.receipts.get(ref) or {}
    current = review["binds"]
    if (current.get("graph_digest") != state.plan["graph"]["sha256"] or not current.get("scope_files")
            or receipt.get("graph_digest") in (None, current["graph_digest"]) or ref not in current["receipts"]
            or receipt.get("kind") != "affected" or receipt.get("task") != task.id or receipt.get("dispatch")
            or ref in state.retired or receipt.get("manual") or receipt.get("late") or not receipt.get("passed")
            or receipt.get("task_scope_digest") != scope or receipt.get("started", 0) <= dispatch._rule_revision(state)):
        return False
    binding = state.dispatches.get(review.get("dispatch")) or {}
    for prior in reversed(history):
        row = state.dispatches.get(prior.get("dispatch")) or {}
        binds = prior.get("binds") or {}
        if (prior.get("assurance") != "correlated_reviewer" or row.get("state") != "signed"
                or row.get("disputed") or not dispatch.valid_upstream(state, row)
                or any(row.get(k) != binding.get(k) for k in ("criteria", "control", "revision"))
                or any(binds.get(k) != current.get(k)
                       for k in ("spec_digest", "scope_digest", "artifacts_digest", "receipts"))):
            return False
        if binds.get("graph_digest") == receipt["graph_digest"]:
            return True
    return False


def _green_matches(state, task, green):
    if green.get("outcome") != "green_ok":
        return False
    red = state.receipts.get(green.get("red")) or {}
    if (red.get("task") != task.id or red.get("outcome") != "red_verified" or red.get("late")
            or red.get("id") in state.retired or red.get("test_digest") != green.get("test_digest")):
        return False
    if red.get("graph_digest") == green.get("graph_digest"):
        return True
    from . import checks, dispatch
    start = state.run_starts.get(red.get("started")) or {}
    return (start.get("spec_digest") == checks.spec_digest(task) and bool(red.get("test_digest"))
            and red.get("started", 0) > dispatch._rule_revision(state))


def _exit_problems(state: Any, task: Any, dependency: bool, lookup: Any) -> List[str]:
    if not task.complete:
        return []
    graph = state.plan["graph"]
    required = graph["tasks"][task.id]["exit_condition"]["required_receipt_types"]
    current_code = getattr(state, "graph_code_digest", None)
    current_scope = getattr(state, "graph_scope_digests", {}).get(task.id)
    review = task.reviews[-1] if task.reviews else {}
    rebound = review.get("rebind") if can_rebind(state, task, review, task.reviews[:-1], current_scope) else None
    receipts = [r for r in state.receipts.values() if r.get("task") == task.id and not r.get("late")
                and r.get("id") not in state.retired
                and (r.get("graph_digest") == graph["sha256"] or r.get("id") == rebound)]
    def current(receipt):
        if receipt.get("id") == rebound:
            return True
        if dependency and task.scopes and current_scope and receipt.get("task_scope_digest"):
            return receipt["task_scope_digest"] == current_scope
        return bool(current_code and receipt.get("code_digest") == current_code)
    good = [r for r in receipts if not r.get("manual") and current(r)
            and release_evidence(state, r) and (r.get("passed") is True or r.get("outcome") == "green_ok")]
    checks = {"evidence": bool(good), "affected": any(r.get("kind") == "affected" for r in good),
              "tdd": any(_green_matches(state, task, r) for r in good),
              "review": bool(task.reviews and task.reviews[-1].get("verdict") == "pass"
                             and (task.reviews[-1].get("binds") or {}).get("graph_digest") == graph["sha256"])}
    problems = ["任务 %s 的退出条件缺少当前 %s 回执。" % (task.id, kind) for kind in required if not checks[kind]]
    if task.release_stage in ("release_readback", "install_readback"):
        from .completion import asset_set_digest
        builds = [r for r in state.receipts.values() if r.get("kind") == "build" and r.get("passed")
                  and not r.get("manual") and r.get("artifacts") and r.get("id") not in state.retired]
        kind = "release" if task.release_stage == "release_readback" else "install"
        build = builds[-1] if builds else None
        candidates = [r for r in good if r.get("kind") == kind and build
                      and r.get("assets_digest") == asset_set_digest(build) and r.get("seq", 0) > build.get("seq", 0)
                      and r.get("source_digest") == build.get("source_digest")]
        if kind == "install":
            release_id = next((d for d in task.deps if state.tasks[d].release_stage == "release_readback"), None)
            releases = [r for r in state.receipts.values() if r.get("task") == release_id
                        and r.get("kind") == "release" and r.get("passed") and not r.get("manual")
                        and release_evidence(state, r)
                        and r.get("assets_digest") == asset_set_digest(build or {}) and r.get("id") not in state.retired
                        and r.get("graph_digest") == graph["sha256"]]
            candidates = [r for r in candidates if releases and r.get("seq", 0) > releases[-1].get("seq", 0)]
        latest_review = task.reviews[-1] if task.reviews else {}
        if not candidates:
            problems.append("任务 %s 缺少绑定当前构建资产、按阶段顺序执行的 %s 命令回执。" % (task.id, kind))
        elif latest_review.get("seq", 0) <= candidates[-1].get("seq", 0):
            problems.append("任务 %s 需要在最新阶段命令回执之后独立复核。" % task.id)
    if task.release_stage == "postpublish_audit":
        seq = (task.reviews[-1] if task.reviews else {}).get("seq", 0)
        for dep in graph["tasks"][task.id]["dependencies"]:
            if state.tasks[dep].release_stage != "prepublish":
                reviewed = state.tasks[dep].reviews
                if not reviewed or seq <= reviewed[-1].get("seq", 0):
                    problems.append("最终审计必须晚于后置任务 %s 的独立评审。" % dep)
    if any(r.get("task") == task.id for r in state.open_failures()):
        problems.append("任务 %s 仍有未闭合的失败命令。" % task.id)
    latest_green = state.latest_green(task.id)
    if latest_green and latest_green.get("outcome") != "green_ok":
        problems.append("任务 %s 最近一次 Green 未通过。" % task.id)
    if state.open_red(task.id):
        problems.append("任务 %s 仍有未闭合的 Red。" % task.id)
    for dep in graph["tasks"][task.id]["dependencies"]:
        if not state.tasks[dep].complete or lookup(state.tasks[dep], True):
            problems.append("任务 %s 的前驱 %s 尚未满足退出条件。" % (task.id, dep))
    return problems


def mandatory(state, task):
    if task.delivery_kind or task.parent and state.tasks.get(task.parent) and state.tasks[task.parent].delivery_kind:
        return True
    if any(row["task"] == task.id and row["state"] != "unsent" for row in state.dispatches.values()):
        return True
    for key in ("@goal", task.id):
        for rule in state.dispatch_constraints.get(key, {}).get("constraints", []):
            if (not rule.get("preference") or rule.get("requires_actual") or rule.get("exclusive")
                    or rule.get("require_member")):
                return True
    return False


def completion_problems(state: Any) -> List[str]:
    problems = structural_problems(state)
    problems.extend("必需交付项已取消：" + t.id for t in state.tasks.values()
                    if not t.active and mandatory(state, t))
    if problems or not state.active_tasks():
        return problems
    lookup = _exit_query(state)
    return [reason for task in state.active_tasks() for reason in lookup(task)]


def _freeze_preview(state: Any) -> Tuple[Any, Optional[str]]:
    """Project the graph the next admission would use. Never edit the input or persist a freeze."""
    if state.graph_errors or state.unknown_events:
        raise GTError("任务图事件损坏：%s" % "; ".join(state.graph_errors), code=EXIT.blocked)
    compiled = compile_state(state)
    previous = state.plan.get("graph")
    if previous == compiled:
        return state, None
    if state.plan.get("applied_revision"):
        # A criteria-only change may be revalidated by the full manual plan path.
        if (previous and previous["tasks"] == compiled["tasks"]
                and previous["goal"]["criteria"] != compiled["goal"]["criteria"]):
            from . import planning
            return planning.preview_current(state), "plan.applied"
        raise GTError("任务图已漂移，请执行 gt plan apply 重新校验。", code=EXIT.blocked)
    trial = copy.copy(state)
    trial.plan = dict(state.plan, graph=compiled)
    return trial, "graph.frozen"


def ensure_frozen(ctx: Any, task_id: Optional[str] = None) -> Any:
    state = ctx.state(refresh=True)
    candidate, operation = _freeze_preview(state)
    tracked = state.goal.get("mode") == "tracked"
    if tracked:
        from . import planning
        action = getattr(ctx.args, "sub", None)
        requested = getattr(ctx.args, "id" if action in ("start", "done") else "task", None)
        targets = [task_id] if task_id else getattr(ctx.args, "tasks", None) or [requested]
        gaps = [gap for key in targets if key in state.tasks
                for gap in planning.task_gaps(state.tasks[key], preparation=action == "start")]
        if gaps:
            raise GTError("任务尚待校验：" + "；".join(gaps), code=EXIT.blocked)
    if operation is None:
        return state
    if operation == "plan.applied":
        from . import planning
        planning.apply_current(ctx, "完成标准变更后重新校验全部任务")
        return ctx.state(refresh=True)
    compiled = candidate.plan["graph"]
    goal_id = state.goal["id"]
    def expect(current):
        ctx.expect_same_goal(goal_id)(current)
        if (current.graph_errors or current.unknown_events or current.binding_seqs != state.binding_seqs
                or current.goal_seq != state.goal_seq or compile_state(current) != compiled):
            raise GTError("冻结期间任务规格变化；请重新读取。", code=EXIT.conflict)
        trial = copy.deepcopy(current)
        trial.plan["graph"] = compiled
        graph_budget.status(trial)  # a revision cannot erase spent work
    ctx.append("graph.frozen", {"graph": compiled}, expect=expect)
    return ctx.state(refresh=True)


def blocked_closure(state: Any) -> List[str]:
    active = {t.id: t for t in state.active_tasks()}
    affected = {t.id for t in active.values() if t.state == "blocked"}
    changed = True
    while changed:
        changed = False
        for t in active.values():
            deps = set(t.deps) | {c.id for c in active.values() if c.parent == t.id}
            if t.id not in affected and deps & affected:
                affected.add(t.id)
                changed = True
    return sorted(affected)


def command_action(state: Any, task_id: str, event_type: str) -> str:
    """Only an admitted prior launch counts. A manual note cannot buy a cheaper first run."""
    prior = state.graph_consumed.get(task_id, {}).get("attempts", 0)
    return "revalidation" if prior and event_type != "tdd.red" else "implementation"


def release_probe(state: Any, task: Any, argv: Optional[List[str]] = None) -> Optional[str]:
    """Only an operator can gather release evidence for one ambiguous once-only dispatch.
    This does not settle the operation or authorize install, retry or completion."""
    from . import control, operations
    if task.release_stage != "release_readback" or control.in_subsession():
        return None
    pending = [op for op in state.operations.values() if op.get("state") in operations.UNSETTLED]
    if len(pending) != 1:
        return None
    op = pending[0]
    if (op.get("state") != "unknown" or op.get("action") != "release"
            or op.get("goal") != state.goal["id"] or op.get("idempotency") != "once"):
        return None
    dispatches = [h for h in op.get("history", []) if h.get("kind") == "dispatched"]
    if len(dispatches) != 1 or dispatches[0].get("goal_seq") != state.goal_seq:
        return None
    if argv is not None and (argv == dispatches[0].get("cmd") or op.get("readback") and argv != op["readback"]):
        return None
    return op["id"]


def _probed(state: Any, task: Any, probe: str) -> bool:
    from .checks import latest_build, asset_set_digest
    receipt = state.latest(task.id, "run")
    build = latest_build(state)
    history = state.operations[probe]["history"]
    return bool(receipt and build and not build.get("manual") and not build.get("late")
                and receipt.get("release_probe") == probe and receipt.get("passed")
                and not receipt.get("manual") and not receipt.get("late") and receipt["id"] not in state.retired
                and receipt.get("kind") == "release" and receipt.get("cmd")
                and release_probe(state, task, receipt["cmd"]) == probe
                and receipt.get("build") == build["id"] and receipt.get("assets_digest") == asset_set_digest(build)
                and receipt.get("graph_digest") == state.plan["graph"]["sha256"]
                and receipt.get("source_digest") and receipt["source_digest"] == build.get("source_digest")
                and receipt.get("code_digest") == getattr(state, "graph_code_digest", None)
                and build["seq"] < history[0]["seq"] <= history[-1]["seq"]
                < receipt.get("started", 0) < receipt["seq"])


def readiness(state: Any) -> Dict[str, Dict[str, Any]]:
    """Action-level decisions on one annotated snapshot, shared by dispatch and views."""
    from . import control, operations, planning
    common = []
    operation = None
    budgets = {}
    try:
        state, operation = _freeze_preview(state)
        budgets = graph_budget.status(state)["tasks"]
    except (GTError, ValueError, TypeError, KeyError) as exc:
        common.append(str(exc))
    if state.unknown_events or state.recovery_errors:
        common.append("账本存在未知事件或中断结算异常。")
    if (state.goal or {}).get("status", "active") != "active":
        common.append("目标已结束。")
    pending = any(op.get("state") in operations.UNSETTLED for op in state.operations.values())
    try:
        control.require_dispatch(state)
    except GTError as exc:
        common.append(str(exc))
    contracts = (state.plan.get("graph") or {}).get("tasks", {})
    lookup = _exit_query(state)
    blocked = set(blocked_closure(state))
    result = {}
    for task in state.active_tasks():
        key = task.id
        reasons = list(common)
        waiting = []
        satisfied = False
        if not common:
            deps = contracts[key]["dependencies"]
            waiting = [d for d in deps if not state.tasks[d].complete or lookup(state.tasks[d], True)]
            if waiting:
                reasons.append("任务图依赖尚未通过：%s。" % ", ".join(waiting))
            if key in blocked or task.state not in ("pending", "in_progress", "done", "accepted"):
                reasons.append("任务 %s 或前驱已阻塞。" % key)
            satisfied = task.complete and not lookup(task)
        remaining = budgets.get(key, {}).get("remaining", {})
        tracked = (state.goal or {}).get("mode") == "tracked"
        gaps = planning.task_gaps(task) if tracked else []
        preparation = planning.task_gaps(task, preparation=True) if tracked else []
        actions = {}
        for action in ("start", "implementation", "revalidation"):
            issues = reasons + (preparation if action == "start" else gaps)
            if action == "start" and task.state not in ("pending", "in_progress"):
                issues.append("任务 %s 当前是 %s，不能开始。" % (key, task.state))
            if not common:
                axis = "revalidations" if action == "revalidation" else "attempts"
                if remaining["work_units"] <= 0 or remaining[axis] <= 0:
                    issues.append("任务 %s 预算耗尽（%s）。" % (key, remaining))
                if action == "revalidation" and command_action(state, key, "run") != "revalidation":
                    issues.append("尚无合法前次执行，不能以复验代替首次执行。")
            actions[action] = issues
        done = reasons + gaps
        if state.dispatch_constraints:
            from . import dispatch
            done.extend(dispatch.work_problems(state, key))
        if task.delivery_kind or (task.parent and getattr(state.tasks.get(task.parent), "delivery_kind", None)):
            from . import delivery
            if not common:
                done.extend(delivery.gaps(state, task))
            if task.delivery_kind:
                for step in ("implementation", "revalidation"):
                    actions[step].append("聚合项只作验收，不执行命令。")
        if state.running and (state.dispatches or state.dispatch_constraints or task.delivery_kind
                              or any(r.get("kind") != "lint" for r in state.running.values())):
            for issues in actions.values():
                issues.append("已有命令在当前工作区运行，请先核清。")
            if any(r.get("task") == key for r in state.running.values()):
                done.append("当前任务命令尚未结算。")
        commands = tuple(actions)
        if pending:
            probe = release_probe(state, task)
            if probe:
                # Explicit evidence only. Never offer this task to automatic dispatch.
                actions["release_readback"] = list(actions[command_action(state, key, "run")])
            for a in commands:
                actions[a].append("外部操作结果未确认，请先对账。")
            if not probe or not _probed(state, task, probe):
                done.append("外部操作结果未确认，请先对账。")
        allowed = [a for a in commands if not actions[a]]
        # Investigation is read-only, never an automatic command or its own exit condition.
        if pending:
            reasons.append("外部操作结果未确认，请先对账。")
        result[key] = {"allowed_actions": allowed, "action_reasons": dict(actions, done=done, investigate=reasons + gaps),
                       "reasons": list(dict.fromkeys(msg for issues in actions.values() for msg in issues)) if not allowed else [],
                       "waiting": waiting, "remaining": remaining, "revision": state.plan["revision"],
                       "satisfied": satisfied, "auto_freeze": bool(operation and allowed)}
    return result


def ready_tasks(state: Any, rows: Optional[Dict[str, Any]] = None) -> List[str]:
    rows = readiness(state) if rows is None else rows
    return sorted(k for k, row in rows.items() if row["allowed_actions"] and not row["satisfied"])


def require_ready(state: Any, task_id: str, action: str = "start") -> None:
    row = readiness(state).get(task_id)
    if not row or action not in row["action_reasons"]:
        raise GTError("任务或动作不在可执行图中。", code=EXIT.blocked)
    reasons = row["action_reasons"][action]
    if reasons:
        raise GTError("；".join(reasons), code=EXIT.blocked)
    if row["auto_freeze"]:
        raise GTError("任务图在准入期间已变化，请重新冻结。", code=EXIT.conflict)


def context_receipt(state: Any, task_id: str, text: str) -> Dict[str, Any]:
    if structural_problems(state):
        raise GTError("上下文包需要当前冻结任务图。", code=EXIT.blocked)
    raw = text.encode("utf-8")
    estimate = (len(raw) + 3) // 4
    limit = state.plan["graph"]["tasks"][task_id]["budget"]["context_tokens"]
    if estimate > limit:
        raise GTError("任务 %s 上下文预算超限：估算 %d > %d。" % (task_id, estimate, limit), code=EXIT.blocked)
    return {"task_id": task_id, "graph_digest": state.plan["graph"]["sha256"], "bytes": len(raw),
            "estimated_tokens": estimate, "limit": limit, "algorithm": "ceil_utf8_bytes_div_4",
            "payload_sha256": graph_budget.sha256_text(text)}


def classify_finding(state: Any, finding: Dict[str, Any], current_source_digest: str = None) -> Dict[str, Any]:
    if structural_problems(state):
        raise GTError("finding 需要当前冻结任务图。")
    if not isinstance(finding, dict) or not finding.get("finding_id") or finding.get("task_id") not in state.plan["graph"]["tasks"]:
        raise GTError("finding 必须绑定当前任务与唯一 ID。")
    if any("remaining" in k for k in finding):
        raise GTError("禁止调用者提交剩余预算；必须重放账本。")
    gates = {"evidence_verified": "observed_only", "in_locked_scope": "new_revision_required",
             "consumer_confirmed": "backlog_candidate", "authorization_boundary_unchanged": "blocked"}
    for key, outcome in gates.items():
        if type(finding.get(key)) is not bool:
            raise GTError("finding 准入字段必须为布尔值。")
        if not finding[key]:
            return {"admitted": False, "classification": outcome, "reason": key}
    if not isinstance(finding.get("evidence_refs"), list) or not finding["evidence_refs"]:
        raise GTError("finding 必须有复现证据引用。")
    task = state.tasks[finding["task_id"]]
    paths = finding.get("paths")
    if not isinstance(paths, list) or not paths or any(not isinstance(p, str) for p in paths):
        raise GTError("finding 必须列出实际修复路径。")
    for path in paths:
        normalized = normalize_scope(path)
        if normalized != path or not matches_any(path, task.scopes) or matches_any(path, task.forbidden_scope):
            return {"admitted": False, "classification": "new_revision_required", "reason": "scope_not_proven"}
    for ref in finding["evidence_refs"]:
        receipt = state.receipts.get(ref)
        if not receipt or receipt.get("task") != task.id or receipt.get("late") or ref in state.retired:
            return {"admitted": False, "classification": "observed_only", "reason": "missing_current_reproduction"}
        failed = (receipt.get("type") == "tdd.red" and receipt.get("outcome") == "red_verified") or (
            receipt.get("type") == "run" and receipt.get("passed") is False and receipt.get("exit_code") not in (124, 126, 127))
        # Red's source digest excludes its test files; code_digest binds the entire
        # tested tree, including those files, just as the live snapshot does.
        reproduced_tree = receipt.get("code_digest", receipt.get("source_digest"))
        if (not failed or not current_source_digest or reproduced_tree != current_source_digest
                or receipt.get("graph_digest") != state.plan["graph"]["sha256"]):
            return {"admitted": False, "classification": "observed_only", "reason": "stale_or_unverified_reproduction"}
    remaining = graph_budget.status(state)["tasks"][finding["task_id"]]["remaining"]
    mapping = {"work_units": "estimated_work_units", "attempts": "estimated_attempts", "revalidations": "estimated_revalidations"}
    for axis, key in mapping.items():
        amount = finding.get(key)
        if type(amount) is not int or amount < 0:
            raise GTError("finding 预计成本必须是非负整数。")
        if amount > remaining[axis]:
            return {"admitted": False, "classification": "blocked", "reason": "budget_exhausted", "remaining": remaining}
    return {"admitted": True, "classification": "admitted", "remaining": remaining,
            "consumer_assurance": state.plan["graph"]["tasks"][finding["task_id"]]["consumer_assurance"],
            "authorization_assurance": "operator_declaration",
            "graph_digest": state.plan["graph"]["sha256"], "finding_sha256": graph_budget.digest(finding)}
