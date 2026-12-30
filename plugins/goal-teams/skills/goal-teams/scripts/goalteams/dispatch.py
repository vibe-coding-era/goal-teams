"""Managed dispatch: one goal-scoped claim and evidence linked to the original instance.

Pure reducer functions never look up host state. The CLI records declarations, not
attestation. An adapter may supply verified capabilities or observations in process.
"""
from __future__ import annotations

from datetime import datetime

from . import checks, control, gitinfo, graph_budget
from .util import EXIT, GTError, now_iso

GOAL = "@goal"
SIGN = ("review", "audit")
LIVE = ("claimed", "sending", "submitted", "accepted", "running", "unknown", "stopping")
STEPS = {
    "sending": ("claimed",),
    "submitted": ("claimed", "sending", "accepted", "running", "returned", "stopping", "rejected", "unknown"),
    "accepted": ("claimed", "sending", "submitted", "unknown"),
    "running": ("accepted",),
    "returned": ("claimed", "sending", "submitted", "accepted", "running", "unknown", "stopping"),
    "rejected": ("claimed", "sending", "submitted", "unknown"),
    "failed": ("accepted", "running", "unknown", "stopping"),
    "blocked": ("accepted", "running", "unknown"),
    "unknown": ("claimed", "sending", "submitted", "accepted", "running", "stopping"),
    "stopping": ("claimed", "sending", "submitted", "accepted", "running", "unknown"),
    "stopped": LIVE,
    "unsent": ("claimed", "stopping", "unknown"),
}
INFO = ("observation", "dispute", "resolve")
ACTIONS = {"red", "test", "implement", "green", "affected", "run", "review", "audit", "investigate"}
OPERATOR = ("lead", "user")


def require(ok, reason: str) -> None:
    if not ok:
        raise GTError(reason, code=EXIT.blocked)


def operator(ctx) -> None:
    control.require_operator("受管委派")
    require(ctx.actor in OPERATOR, "只有操作者能登记指令、委派和结算。")


def _words(items) -> bool:
    return isinstance(items, list) and all(isinstance(x, str) and x.strip() for x in items)


def _time(value):
    try:
        stamp = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
        if stamp.strftime("%Y-%m-%dT%H:%M:%SZ") != value:
            raise ValueError
    except (ValueError, TypeError):
        raise GTError("截止时间须为 UTC YYYY-MM-DDTHH:MM:SSZ。")
    return value


def _constraints(state, task):
    return [state.dispatch_constraints[k] for k in dict.fromkeys((GOAL, task)) if k in state.dispatch_constraints]


def revision(state, task_id=GOAL):
    return max((r["seq"] for r in _constraints(state, task_id)), default=0)


def denied(state, action, task_id=GOAL):
    return any(r.get("pause") or action in r.get("deny", []) or "*" in r.get("deny", [])
               for r in _constraints(state, task_id))


def _deadline(state, task):
    lease = state.lease or {}
    dates = [r.get("deadline_at") for r in _constraints(state, task)]
    if lease.get("status") == "active":
        dates.append(lease.get("deadline_at"))
    return min((d for d in dates if d), default=None)


def require_action(state, action, task_id=GOAL):
    require(not denied(state, action, task_id), "操作者已暂停或禁止该动作：%s。" % action)
    end = _deadline(state, task_id)
    require(not end or now_iso() < end, "操作已达截止时间。")


def _epoch(state):
    lease = state.lease or {}
    return lease.get("epoch") if lease.get("status") == "active" else None


def _identity(ctx, state):
    binding = control.project_binding(ctx.project)
    return {"project_id": binding["GT_LOOP_PROJECT"], "root": binding["GT_LOOP_ROOT"],
            "workspace": str(ctx.project.work_tree.resolve()), "goal_seq": state.goal_seq}


def _match(ctx, state, d, historical=False):
    identity = _identity(ctx, state)
    if historical:
        identity["goal_seq"] = d["goal_seq"]
    require(all(d.get(k) == v for k, v in identity.items()), "派发不属于该项目、目标或工作区。")


def _graph(state):
    return (state.plan.get("graph") or {}).get("sha256")


def _rule_revision(state):
    """Latest effective version change in this goal. Re-registering a link is idempotent."""
    versions, revision = {}, 0
    for item in state.context:
        if item.get("kind") != "rule":
            continue
        link, version = item.get("link"), item["label"]
        if versions.get(link) != version:
            versions[link] = version
            revision = item["seq"]  # A → B → A must still fence claims issued under the first A.
    return revision


def _review_stamp(ctx, state, task):
    """Exclude observations and the signature itself. Include dependencies and the reviewed evidence."""
    revision = _rule_revision(state)
    rules = {"rule_revision": revision} if revision else {}
    if task == GOAL:
        return graph_budget.digest({
            **rules,
            "source": checks.Live(ctx.project, state).source(), "head": gitinfo.head(ctx.project.work_tree),
            "criteria": state.goal.get("criteria"), "bindings": state.binding_seqs,
            "accept": state.acceptances, "receipts": list(state.receipts), "retired": state.retired,
            "reviews": [[t.id, t.state, [r["seq"] for r in t.reviews]] for t in state.active_tasks()],
            "audits": [r["seq"] for r in state.goal_reviews], "operations": state.operations})
    task_obj = state.tasks[task]
    deps = state.plan["graph"]["tasks"][task]["dependencies"]
    return graph_budget.digest({
        **rules,
        "binding": checks.review_binding(ctx.project, state, task_obj),
        "prior": [r["seq"] for r in task_obj.reviews],
        "upstream": [[dep, checks.review_binding(ctx.project, state, state.tasks[dep]),
                      [r["seq"] for r in state.tasks[dep].reviews]] for dep in deps]})


def valid_upstream(state, row):
    """Only explicit citations inherit an objection. Never borrow a prior goal's authority."""
    pending, seen = list(row.get("upstream", [])), set()
    while pending:
        key = pending.pop()
        if key in seen:
            continue
        seen.add(key)
        current = state.dispatches.get(key)
        prior = current or state.dispatch_archive.get(key)
        if not prior or prior.get("disputed") or prior["state"] not in ("signed", "returned"):
            return False
        if current and (prior["graph_digest"] != _graph(state) or prior["revision"] != revision(state, prior["task"])):
            return False
        pending.extend(prior.get("upstream", []))
    return True


def _current(ctx, state, d):
    _match(ctx, state, d)
    task = d["task"]
    require(state.goal.get("status") == "active" and _epoch(state) == d["epoch"]
            and d["revision"] == revision(state, task) and _graph(state) == d["graph_digest"]
            and d["control"] == state.control.get("seq") and state.plan.get("frozen")
            and d["criteria"] == state.binding_seqs, "目标、租约、指令、控制面或任务图已变更。")
    require(valid_upstream(state, d), "当前委派的上游证据已失效。")
    require_action(state, "dispatch", task)
    require(not d.get("disputed"), "原始实例有未解决的反证。")
    for action in d["actions"]:
        require_action(state, action, task)
    if d.get("deadline_at"):
        require(now_iso() < d["deadline_at"], "派发已到期。")
    if d["actions"][0] in SIGN or d["state"] in ("claimed", "sending", "submitted"):
        require(d["snapshot"] == _review_stamp(ctx, state, task), "原审查快照已变化，需重新委派。")
    else:
        # An accepted writer may change its own files, but still needs the current rules.
        require(_rule_revision(state) < d["seq"], "已登记规则版本变化，需重新委派。")


def _facts(d, records):
    """Apply in order to a temporary projection; either all facts are valid or none take effect."""
    d = dict(d, facts=list(d["facts"]))
    # Keep separate objections; resolving one must never erase another.
    disputes = list(d.get("disputes", ()))
    for fact in records:
        kind = fact.get("kind")
        require(isinstance(kind, str) and (kind in STEPS or kind in INFO), "未知派发事实。")
        if fact in d["facts"]:
            continue
        require(d["payload_sha256"] == fact.get("payload_sha256"), "派发内容摘要不符。")
        instance = fact.get("instance")
        if kind not in ("sending", "submitted", "stopping", "unsent", "unknown", "rejected"):
            require(isinstance(instance, str) and instance.strip(), "缺少实例引用。")
        if instance:
            require(isinstance(instance, str) and len(instance) <= 200 and
                    (not d.get("instance") or instance == d["instance"]), "实例引用不一致。")
            d["instance"] = instance
        if kind in STEPS:
            require(d["state"] in STEPS[kind], "非法派发状态转换：%s → %s。" % (d["state"], kind))
            if (kind in ("unsent", "stopped") or
                    (d["state"] in ("unknown", "stopping") and d.get("writing")
                     and kind not in ("unknown", "stopping"))):
                require(fact.get("verified") and fact.get("evidence"), "未证实终止或发送权已失效。")
            if kind == "unsent":
                require(fact.get("revoked") and not d.get("sent"), "未能证明从未发送且旧发送权已撤销。")
            if kind in ("submitted", "returned", "accepted", "running"):
                d["sent"] = True
            if kind in ("unsent", "stopped"):
                d["ended"] = fact["evidence"]
            if kind == "failed":
                require(isinstance(fact.get("reason"), str) and fact["reason"].strip(), "失败须保留原因。")
                d["failure"] = fact["reason"]
            # A synchronous receiver can already have reported its later state.
            if kind != "submitted" or d["state"] in ("claimed", "sending"):
                d["state"] = kind
        elif fact.get("verified"):
            require(fact.get("evidence") and fact.get("source") and fact.get("interval"), "可信观察需要来源、区间和凭证。")
            if kind == "resolve":
                require(fact.get("addresses") in disputes, "澄清未指回原争议。")
                disputes.remove(fact["addresses"])
            elif kind == "dispute":
                disputes.append(graph_budget.digest(fact))
        if fact.get("verified") and kind not in ("resolve", "dispute"):
            model = fact.get("model")
            if model:
                d["observed"] = model
            if ((model and d["requested"] != "inherit" and model not in (d["requested"], d["canonical"]))
                    or any(d.get(k) and fact.get(k) not in (None, d[k]) for k in ("provider", "effort"))):
                disputes.append(graph_budget.digest(fact))
                d.pop("verified_model", None)
            elif (kind == "observation" and model and fact.get("complete") is True
                  and fact.get("interval") == "full" and all(not d.get(k) or d[k] == fact.get(k)
                                                           for k in ("provider", "effort"))):
                d["verified_model"] = True
        d["facts"].append(fact)
    if disputes:
        d["disputes"] = disputes
        d["disputed"] = disputes[0]
    else:
        d.pop("disputes", None)
        d.pop("disputed", None)
    return d


def observe(state, kind, data, seq):
    """Reducer for the three managed event types. Corrupt transitions fail closed."""
    try:
        if kind == "dispatch.fact" and data["id"] in state.dispatch_archive:
            row = state.dispatch_archive[data["id"]]
            require(data["goal_seq"] == row["goal_seq"] and all(f["kind"] in INFO for f in data["facts"]),
                    "跨目标只允许原实例的可信观察或争议。")
            state.dispatch_archive[data["id"]] = _facts(row, data["facts"])
            return
        require(state.goal_seq == data["goal_seq"], "派发记录目标不符。")
        if kind == "dispatch.constraint":
            task = data["task"]
            prior = state.dispatch_constraints.get(task, {})
            require(_words(data.get("deny", [])) and type(data.get("pause", False)) is bool,
                    "指令结构不合法。")
            state.dispatch_constraints[task] = dict(prior, **data, seq=seq)
        elif kind == "dispatch.started":
            ident = data["id"]
            require(ident == "D%d" % seq and _words(data["actions"]) and data["actions"]
                    and set(data["actions"]) <= ACTIONS and data["payload_sha256"] and data["key"]
                    and data["member"] and data["host"] and data["root"] and data["workspace"]
                    and data["revision"] == revision(state, data["task"])
                    and not any(d["key"] == data["key"] for d in state.dispatches.values()), "委派重复或损坏。")
            state.dispatches[ident] = dict(data, seq=seq, facts=[], state="claimed")
        else:
            ident = data["id"]
            state.dispatches[ident] = _facts(state.dispatches[ident], data["facts"])
    except (GTError, KeyError, ValueError, TypeError, AttributeError) as exc:
        state.recovery_errors.append("委派记录 %d 无效：%s" % (seq, exc))


def reviewed(state, data, seq):
    d = state.dispatches.get(data["dispatch"])
    if (not d or d.get("state") != "returned" or d.get("disputed")
            or data.get("payload_sha256") != d["payload_sha256"]
            or data.get("instance") != d.get("instance") or data.get("task") != d["task"]
            or data.get("by") != d["member"] or d["actions"][0] not in SIGN):
        state.recovery_errors.append("审核未绑定有效原实例：seq %d" % seq)
        return False
    d.update(state="signed" if data["verdict"] == "pass" else "rejected", reviewed_seq=seq)
    # A late, previously returned opinion can no longer create another signing right.
    for old in state.dispatches.values():
        if (old["task"] == d["task"] and old["actions"] == d["actions"]
                and old["state"] == "returned" and old["seq"] < d["seq"]):
            old["state"] = "superseded"
    return True


def cited(state):
    """Retain the identity of material actually in use, never the previous goal's authority."""
    latest = {}
    for receipt in state.receipts.values():
        latest[(receipt.get("task"), receipt["type"], receipt.get("kind"))] = receipt
    keep = {r.get("dispatch") for r in latest.values()}
    keep.update(t.reviews[-1].get("dispatch") for t in state.active_tasks() if t.reviews)
    keep.update(r.get("dispatch") for r in state.goal_reviews if r.get("verdict") == "pass")
    pending = list(keep)
    while pending:
        for ref in state.dispatches.get(pending.pop(), {}).get("upstream", []):
            if ref not in keep:
                keep.add(ref)
                pending.append(ref)
    fields = ("upstream", "task", "goal_seq", "project_id", "root", "workspace", "id", "instance", "state", "host",
              "member", "canonical", "requested", "payload_sha256", "effort", "provider", "disputed", "disputes")
    return {k: dict({f: row[f] for f in fields if f in row}, facts=[])
            for k, row in state.dispatches.items() if k in keep}


def archived_problems(state):
    return ["历史委派 %s 的有效证据存在争议。" % ident for ident, row in state.dispatch_archive.items()
            if row.get("disputed")]


def _affected(state):
    """A historical rejection is not a veto over unrelated new evidence."""
    sources = {(d["task"], action): d for d in state.dispatches.values()
               if d["state"] not in ("unsent", "superseded") for action in d["actions"]}
    bad = {d["task"] for d in sources.values() if not valid_upstream(state, d)}
    for task in state.active_tasks():
        if task.reviews:
            last = task.reviews[-1]
            d = state.dispatches.get(last.get("dispatch"))
            if d and (not valid_upstream(state, d) or d.get("disputed") or d["revision"] != revision(state, task.id)
                      or d["graph_digest"] != _graph(state) or d["criteria"] != state.binding_seqs):
                bad.add(task.id)
    if state.goal_reviews:
        for review in reversed(state.goal_reviews):
            d = state.dispatches.get(review.get("dispatch"))
            if d and (not valid_upstream(state, d) or d.get("disputed") or d["revision"] != revision(state, GOAL)
                      or d["graph_digest"] != _graph(state) or d["criteria"] != state.binding_seqs):
                bad.add(GOAL)
            if review.get("dispatch"):
                break
    latest = {}
    for receipt in state.receipts.values():
        latest[receipt.get("task"), receipt["type"], receipt.get("kind")] = receipt
    for receipt in latest.values():
        d = state.dispatches.get(receipt.get("dispatch"))
        if d and (not valid_upstream(state, d) or d.get("disputed") or d["revision"] != revision(state, d["task"])):
            bad.add(d["task"])
    edges = (state.plan.get("graph") or {}).get("tasks", {})
    while True:
        impacted = {key for key, row in edges.items() if bad.intersection(row["dependencies"])}
        if impacted <= bad:
            return bad
        bad.update(impacted)


def _obligatory(rule, member):
    if rule.get("require_member"):
        return True
    if rule.get("preference") and not (rule.get("requires_actual") or rule.get("exclusive")):
        return False
    if rule.get("member"):
        from .selection import targets
        return member in targets(rule["member"])
    return True


def _submitted(row):
    # A manual return is not proof of submission with a specified configuration.
    facts = row.get("facts", [])
    if row.get("verified_model") or any(f.get("verified") and f["kind"] == "submitted" for f in facts):
        return True
    return (row.get("requested") in (None, "inherit") and not row.get("provider") and not row.get("effort")
            and not any(f["kind"] == "sending" for f in facts))


def work_problems(state, task_id=None):
    issues = []
    for key, limit in state.dispatch_constraints.items():
        for rule in limit.get("constraints", []):
            actions = rule.get("actions", [rule.get("action")])
            for action in actions:
                if not action or action in SIGN:
                    continue
                targets = [key] if key != GOAL else [t.id for t in state.active_tasks() if not t.delivery_kind]
                for target in targets:
                    if task_id is not None and task_id != target:
                        continue
                    row = next((r for r in reversed(list(state.dispatches.values()))
                                if r["task"] == target and action in r["actions"] and r["state"] != "unsent"), {})
                    if not _obligatory(rule, row.get("member")):
                        continue
                    if (not _submitted(row) or row.get("state") != "returned" or not row.get("sent") or not row.get("instance")
                            or row.get("disputed") or not valid_upstream(state, row)
                            or row["revision"] != revision(state, target) or row["graph_digest"] != _graph(state)
                            or (row.get("requires_actual") or row.get("exclusive")) and not row.get("verified_model")
                            or action in ("red", "green", "run", "affected") and not any(
                                r.get("dispatch") == row["id"] and r.get("dispatch_phase") == action
                                and r["id"] not in state.retired and (r.get("passed") is True
                                or r.get("outcome") in ("red_verified", "green_ok")) for r in state.receipts.values())):
                        issues.append("%s 缺少指定 %s 步骤的当前证据。" % (target, action))
    return issues


def problems(state, task_id=None, release=False):
    """Current blockers for a task or the goal. Called from annotation and finish."""
    issues = archived_problems(state) if release or (state.goal or {}).get("phase") == "release" else []
    if not state.dispatches and not state.dispatch_constraints:
        return issues
    issues.extend(work_problems(state, task_id))
    if task_id is None and denied(state, "finish"):
        issues.append("目标当前暂停。")
    latest = {}
    for d in state.dispatches.values():
        key = d["task"]
        if task_id is not None and task_id != key:
            continue
        if d["state"] in LIVE or (d["state"] == "returned" and d["actions"][0] in SIGN):
            issues.append("%s 有未核清委派 %s。" % (key, d["id"]))
        if d["state"] != "unsent":
            for action in d["actions"]:
                latest[key, action] = d
    for (key, action), row in latest.items():
        if action in SIGN and row["state"] not in LIVE + ("returned", "signed"):
            issues.append("%s 尚缺受管审核。" % key)
        if row["state"] in ("returned", "signed") and not _submitted(row):
            issues.append("%s 缺少配置提交凭证（%s）。" % (key, row["id"]))
        if (row.get("requires_actual") or row.get("exclusive")) and not row.get("verified_model"):
            issues.append("%s 缺少强制型号实测记录（%s）。" % (key, row["id"]))
        if row.get("disputed") and action not in SIGN and action != "investigate":
            issues.append("%s 有未核清的实际运行争议。" % key)
    for key, limit in state.dispatch_constraints.items():
        if task_id is not None and key not in (task_id, GOAL):
            continue
        for rule in limit.get("constraints", []):
            actions = rule.get("actions") or ([rule["action"]] if rule.get("action") else [])
            for action in actions:
                if action not in SIGN:
                    continue
                targets = [GOAL] if action == "audit" else [key] if key != GOAL else [
                    t.id for t in state.active_tasks() if t.validator]
                for target in targets:
                    if task_id is not None and target != task_id:
                        continue
                    row = latest.get((target, action))
                    if not _obligatory(rule, (row or {}).get("member")):
                        continue
                    if not row or row["state"] != "signed" or row["revision"] != revision(state, target):
                        issues.append("%s 的指定审核尚未通过。" % target)
    for key in sorted(_affected(state)):
        if task_id is None or key == task_id:
            issues.append("%s 仍引用失效的受管证据。" % key)
    return issues


def _holds(state, writing=False, resources=(), ignore=None, immutable_snapshot=None):
    # Resource names are declarations, not proof of separation (aliases, ports,
    # mounted data). Only an adapter-attested immutable, resource-free read can
    # overlap a writer. Two reads of the live workspace do not mutate each other.
    isolated = immutable_snapshot and not resources and not writing
    for d in state.dispatches.values():
        if d["id"] == ignore or d["state"] not in LIVE:
            continue
        other_isolated = d.get("immutable_snapshot") and not d["resources"] and not d["writing"]
        require(isolated or other_isolated or not (writing or d["writing"] or resources and d["resources"]),
                "写入或共享资源被 %s 占用，须先核清。" % d["id"])


def _require_red(project, state, task):
    """Bind Red to this task and its actual tests, not unrelated plan revisions."""
    if not state.tasks[task].tdd:
        return
    red = state.open_red(task)
    require(red and red["outcome"] == "red_verified", "实现或 Green 缺少已验证的 Red。")
    start = state.run_starts.get(red.get("started"), {})
    require(start.get("task") == task and start.get("spec_digest") == checks.spec_digest(state.tasks[task]),
            "Red 与当前任务规格不符，请重新执行 Red。")
    require(red["started"] > _rule_revision(state), "Red 后项目规则已变更，需复验。")
    require(not checks.test_files_changed(project, red), "测试文件已变化，请重新执行 Red。")


def _steps(project, state, d, phase):
    actions = d["actions"]
    task = d["task"]
    require(phase in actions, "动作未被派发。")
    if phase in ("green", "implement"):
        _require_red(project, state, task)
    if phase == "affected" and state.tasks[task].tdd:
        require(state.latest_green(task) and not state.open_red(task), "受影响面检查须在 Green 之后。")
    require(not any(r.get("dispatch") == d["id"] for r in state.running.values()), "原动作尚在执行。")
    seen = [r for r in state.receipts.values() if r.get("dispatch") == d["id"]]
    if phase not in SIGN:
        require(not any(r.get("dispatch_phase") == phase for r in seen), "同次派发不能重复执行该步骤。")
        for previous in actions[:actions.index(phase)]:
            if previous != "implement":
                require(any(r.get("dispatch_phase") == previous for r in seen), "缺少上一步命令回执。")


def bind(ctx, state, dispatch_id, task_id, phase, member=None):
    """Check the original assignment, not a newly rendered description of it."""
    d = state.dispatches.get(dispatch_id)
    require(d and task_id == d["task"] and (member is None or member == d["member"]), "角色或任务不匹配。")
    _current(ctx, state, d)
    _steps(ctx.project, state, d, phase)
    require(_submitted(d), "缺少配置提交凭证。")
    if phase in SIGN:
        require(d["state"] == "returned", "应先登记原实例已返回。")
        require(not (d["requires_actual"] or d["exclusive"]) or d.get("verified_model"), "缺少完整运行型号证据。")
        for other in state.dispatches.values():
            if (other["id"] != d["id"] and other.get("instance") == d["instance"]
                    and (phase == "audit" or task_id == other["task"])
                    and (other["writing"] or phase == "audit" and "review" in other["actions"])):
                raise GTError("实例参与了实现或前序审核，不能独审。", code=EXIT.blocked)
    else:
        require(d["state"] in ("accepted", "running"), "成员尚未受理，或委派已停止。")
        _holds(state, writing=True, ignore=d["id"])
    return {"dispatch": d["id"], "instance": d["instance"], "payload_sha256": d["payload_sha256"],
            "dispatch_phase": phase, "dispatch_snapshot": d.get("snapshot")}


def before_run(ctx, previous, started):
    """No command launch after revocation, loss of lease, or a concurrent settlement."""
    latest = ctx.state(refresh=True)
    data = latest.running.get(started["seq"])
    require(data and latest.goal_seq == previous.goal_seq and latest.goal["status"] == "active"
            and data.get("actor") == ctx.actor and data["cmd"] == started["data"]["cmd"]
            and latest.control.get("seq") == previous.control.get("seq")
            and _graph(latest) == _graph(previous), "命令开始记录失效。")
    task = data.get("task") or GOAL
    require_action(latest, "run", task)
    require_action(latest, "run.started", task)
    require_action(latest, _phase(data), task)
    if data.get("dispatch"):
        row = latest.dispatches.get(data["dispatch"])
        require(row and row["state"] in ("accepted", "running") and row["instance"] == data["instance"]
                and row["member"] == ctx.actor, "派发实例已失效。")
        _current(ctx, latest, row)
        if _phase(data) == "green":
            _require_red(ctx.project, latest, task)
    else:
        control.require_holder(ctx, latest)
        require(revision(latest, task) == revision(previous, task) and _epoch(latest) == _epoch(previous),
                "命令启动资格已变化。")


def _phase(data):
    return {"tdd.red": "red", "tdd.green": "green", "affected": "affected"}.get(data.get("kind"), "run")


def before_send(ctx, latest, previous, action):
    control.require_holder(ctx, latest)
    require_action(latest, action)
    require(_epoch(latest) == _epoch(previous) and revision(latest) == revision(previous), "发送资格已变化。")
    if action in ("tag", "release", "install", "deploy"):
        require(not archived_problems(latest) and not _affected(latest), "仍有未解决的发布依据争议。")


def _time_guard(ctx, state, task, deadline=None):
    old = ctx.project.time_guard
    end = min((d for d in (deadline, _deadline(state, task)) if d), default=None)
    if end:
        def final(kind, stamp):
            if old:
                old(kind, stamp)
            require(stamp < end, "派发或签收已到截止时间。")
        ctx.project.time_guard = final


def guard(ctx, state, kind, data):
    """Called only inside the ledger transaction after a real command/receipt has been built."""
    if (state.dispatches or state.dispatch_constraints) and ctx.actor not in OPERATOR:
        # Check privileges before the exemptions for reporting and settlement.
        receipt = kind in ("run", "tdd.red", "tdd.green") and data.get("started")
        proposing = kind == "control.proposal" and any(
            row["member"] == ctx.actor and row["writing"] and row["state"] in ("accepted", "running")
            for row in state.dispatches.values())
        require(receipt or proposing or kind in ("run.started", "task.state", "tdd.confirm"),
                "受管成员不能自行记账或修改控制。")
    if kind in ("control.set", "control.decision", "goal", "loop.lease", "loop.lease.end"):
        require(ctx.actor in OPERATOR, "成员无权取得或变更推进权。")
    if kind in ("operation.withdrawn", "operation.result", "operation.reconciled", "operation.confirmed",
                "run.interrupted", "dispatch.fact", "dispatch.constraint", "loop.round", "loop.lease.end",
                "report", "reflect", "control.proposal", "control.set", "control.decision"):
        return
    if kind in ("run", "tdd.red", "tdd.green") and data.get("started"):
        started = state.run_starts.get(data["started"], {})
        if started.get("dispatch"):
            for k in ("dispatch", "instance", "payload_sha256", "dispatch_phase"):
                data[k] = started[k]
            d = state.dispatches.get(started["dispatch"])
            try:
                require(d and d["state"] in ("accepted", "running"), "原实例已停止。")
                _current(ctx, state, d)
            except GTError:
                data["late"] = data.get("late") or "dispatch_changed"
        return
    if kind == "loop.lease":
        if (state.lease or {}).get("status") == "active":
            require((state.lease or {}).get("kind") not in ("session", "persistent")
                    and data.get("kind") not in ("session", "persistent"), "已有普通推进者。")
        if data.get("kind"):
            require(not state.running, "原命令未结算。")
            _holds(state, writing=True)
        return
    if kind == "goal":
        require(not _epoch(state) or not state.lease.get("kind"), "请先结束原推进者。")
        if state.dispatches or state.dispatch_constraints:
            require(state.goal.get("outcome") in ("achieved", "user_stopped") and not state.running
                    and not any(d["state"] in LIVE for d in state.dispatches.values()),
                    "不能替换受管委托以重置义务。请在原目标续接，或明确终止并核清。")
        return
    if kind == "loop.decide" and data.get("outcome") not in (None, "achieved"):
        require(ctx.actor in OPERATOR, "成员不能结束整个目标。")
        return
    if kind == "loop.next" and data.get("stop") and data.get("decision") not in (None, "achieved", "continue"):
        require(ctx.actor in OPERATOR, "成员不能结束整个目标。")
        control.require_holder(ctx, state)
        return
    task = data.get("task") or (data.get("id") if kind == "task.state" else GOAL)
    claim = data.get("dispatch") or getattr(ctx.args, "dispatch", None)
    if not claim or kind not in ("run.started", "task.state", "tdd.confirm"):
        control.require_holder(ctx, state)
    if kind in ("operation.prepared", "operation.dispatched"):
        op = data if kind == "operation.prepared" else state.operations[data["id"]]
        if op["action"] in ("tag", "release", "install", "deploy"):
            require(not archived_problems(state) and not _affected(state), "仍有未解决的发布依据争议。")
    if not state.dispatches and not state.dispatch_constraints:
        require(not claim, "找不到委派。")
        return
    if ctx.actor not in OPERATOR:
        require(claim, "受管成员必须携带有效委派。")
    if kind == "operation.dispatched":
        action = state.operations[data["id"]]["action"]
    elif kind == "operation.prepared":
        action = data["action"]
    else:
        action = kind
    require_action(state, action, task)
    if kind in ("dispatch.started", "run.started"):
        require_action(state, kind.split(".")[0], task)
    _time_guard(ctx, state, task)
    if kind == "dispatch.started":
        _time_guard(ctx, state, task, data.get("deadline_at"))
        return
    if kind == "goal.finished":
        require(not problems(state), "受管委派或争议尚未核清。")
    if kind == "task.state":
        if ctx.actor not in OPERATOR:
            require(data["to"] == "in_progress", "受管成员不能关闭任务。")
        if claim:
            d = state.dispatches.get(claim)
            require(d and d["writing"] and d["member"] == ctx.actor and d["task"] == task
                    and d["state"] in ("accepted", "running"), "不能以该委派启动任务。")
            _current(ctx, state, d)
            require(_submitted(d), "缺少配置提交凭证。")
        if data["to"] in ("done", "in_progress"):
            _holds(state, writing=True, ignore=claim)
    if kind not in ("review", "run.started", "tdd.confirm", "run"):
        return
    phase = {"review": "audit" if task == GOAL else "review", "tdd.confirm": "red"}.get(kind)
    phase = phase or _phase(data)
    require_action(state, phase, task)
    if not claim:
        if kind != "review":
            _holds(state, writing=True)
        elif task != GOAL:
            require(not problems(state, task), "该任务仍有受管审核、在途或争议。")
        require(not any(d["task"] == task and phase in d["actions"] and d["state"] != "unsent"
                        for d in state.dispatches.values()),
                "已登记委派的步骤必须通过原实例取证。")
        require(not any(any(c.get("action", phase) == phase and phase in c.get("actions", [phase])
                            and _obligatory(c, data.get("by", ctx.actor)) for c in r.get("constraints", []))
                        for r in _constraints(state, task)), "指定步骤缺少受管委派。")
        return
    if kind == "review":
        require(not work_problems(state, None if task == GOAL else task), "尚缺指定步骤的当前证据。")
        require(not data.get("self"), "自评不履行独立义务。")
    if kind == "tdd.confirm":
        receipt = state.receipts.get(data["red"], {})
        d = state.dispatches.get(claim)
        require(d and receipt.get("dispatch") == claim and d["member"] == ctx.actor
                and d["state"] in ("accepted", "running"), "Red 回执不属于该委派。")
        _current(ctx, state, d)
        return
    member = data["by"] if kind == "review" else ctx.actor
    data.update(bind(ctx, state, claim, task, phase, member))
    d = state.dispatches[claim]
    _time_guard(ctx, state, task, d.get("deadline_at"))
    if kind == "run.started":
        data["graph_context"] = d["context"]
