"""CLI for managed delegation. No host SDK, daemon or implicit host invocation."""
from __future__ import annotations

import json
from pathlib import Path

from . import control, dispatch as d, graph_budget, graph_contract, operations
from .context import out
from .dispatch import GOAL, LIVE, SIGN, operator, require
from .util import EXIT, GTError, canonical_json, now_iso, sha256_text

# Fields asserting real isolation, attestation, aliases, native injection, etc.
# are deliberately absent. They can only come from an integrating host.
REQUEST = {"key", "task", "host", "member", "actions", "entry", "purpose", "resources",
           "retry_of", "model", "provider", "effort", "exclusive", "cross_domain",
           "requires_actual", "deadline_at", "mode", "critical", "visual", "fixed_assertion",
           "graph_digest", "revision", "goal_seq", "upstream"}
CHANGE = {"task", "constraints", "reason", "deadline_at", "pause", "deny", "pilot", "reserve",
          "lift_deny", "clear_actions"}
RULE = {"source", "task", "member", "action", "actions", "host", "model", "models", "provider", "effort",
        "preference", "requires_actual", "exclusive", "require_member"}
FACT = {"kind", "instance", "payload_sha256", "evidence", "reason", "addresses",
        "host", "member", "source", "interval", "model", "provider", "effort", "complete", "revoked"}


class _Existing(Exception):
    """Abort before writing a journal, with the original result minus send authority."""
    def __init__(self, row):
        self.row = row


def _read(ctx):
    try:
        return json.loads(Path(ctx.args.file).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise GTError("无法读取 JSON：%s" % exc) from exc


def _subset(item, fields):
    require(isinstance(item, dict) and not (set(item) - fields), "请求结构或字段未获准。")


def amend(ctx, change):
    operator(ctx)
    state = ctx.active_goal_required()
    _subset(change, CHANGE)
    task = change.get("task", GOAL)
    require(isinstance(task, str) and (task == GOAL or task in state.tasks), "未知指令对象。")
    require(isinstance(change.get("reason"), str) and change["reason"].strip(), "缺少更正依据。")
    require(set(change) - {"task", "reason"}, "没有更正内容。")
    require(d._words(change.get("deny", [])), "禁令应为动作列表。")
    for key in ("pause", "pilot"):
        require(key not in change or type(change[key]) is bool, "指令开关必须是布尔值。")
    if change.get("deadline_at") is not None:
        d._time(change["deadline_at"])
    rules = change.get("constraints", [])
    require(isinstance(rules, list) and all(isinstance(c, dict) and c and c.get("source", "user") == "user"
            and c.get("task", task) == task and d._words(c.get("actions", [])) for c in rules),
            "只能登记当前范围的明确用户要求。")
    for rule in rules:
        _subset(rule, RULE)
        actions = rule.get("actions", [rule["action"]] if "action" in rule else [])
        require(not ("actions" in rule and "action" in rule) and d._words(actions)
                and set(actions) <= d.ACTIONS and ("actions" not in rule or actions), "指定动作无效。")
        require(all(type(rule.get(k, False)) is bool for k in ("preference", "requires_actual",
                                                               "exclusive", "require_member")), "约束开关须为布尔值。")
        require(not rule.get("require_member") or (actions and rule.get("member")),
                "明确分工需指定成员及动作。")
        if "member" in rule:
            from .selection import targets
            targets(rule["member"])
        require("audit" not in actions or task == GOAL, "终审只能登记在目标上。")
    if "pilot" in change or "reserve" in change:
        require(task == GOAL and type(change.get("reserve", 0)) is int and change.get("reserve", 0) >= 0,
                "试点名额必须是目标级非负整数。")
        require(not state.dispatches, "开始后不得改变试点分组或预留。")

    # Store complete lists for replay. Unrelated additions must never cancel an instruction.
    prior = state.dispatch_constraints.get(task, {})
    change = dict(change)
    lift, clear = change.pop("lift_deny", []), change.pop("clear_actions", [])
    require(d._words(lift) and set(lift) <= set(prior.get("deny", []))
            and not set(lift).intersection(change.get("deny", [])), "撤销禁令必须指向当前禁令。")
    require(d._words(clear) and set(clear) <= d.ACTIONS, "撤销的动作无效。")
    if lift or "deny" in change:
        change["deny"] = sorted((set(prior.get("deny", [])) - set(lift)) | set(change.get("deny", [])))
    if clear or "constraints" in change:
        merged = []
        for rule in prior.get("constraints", []):
            actions = set(rule.get("actions") or ([rule["action"]] if "action" in rule else d.ACTIONS))
            if actions.intersection(clear):
                if not actions.difference(clear):
                    continue
                rule = dict(rule, actions=sorted(actions.difference(clear)))
                rule.pop("action", None)
            merged.append(rule)
        merged.extend(r for r in rules if r not in merged)
        change["constraints"] = merged

    def check(current):
        require(current.dispatch_constraints.get(task) == state.dispatch_constraints.get(task),
                "期间约束已变化，请重新核对指令。")
        if "pilot" in change or "reserve" in change:
            require(not current.dispatches, "开始后不得改变试点分组或预留。")

    return ctx.append("dispatch.constraint", dict(change, task=task, goal_seq=state.goal_seq),
                      expect=check)["data"]


def _pilot_remaining(state, rows, request):
    """Lower bound after this submission. Count hard splits without loading other role bodies."""
    from . import packets, selection
    active = LIVE + ("returned", "signed")
    covered = {(r["task"], a) for r in rows if r["state"] in active and not r.get("disputed")
               and r["revision"] == d.revision(state, r["task"]) and r["graph_digest"] == d._graph(state)
               for a in r["actions"]}
    covered.update((request["task"], a) for a in request["actions"])
    audit = ((state.goal.get("gates") or {}).get("audit") or {}).get("required")
    work = reviews = 0
    for t in state.active_tasks():
        rules = [c for limit in d._constraints(state, t.id) for c in limit.get("constraints", [])
                 if not c.get("preference") or any(c.get(k) for k in ("require_member", "requires_actual", "exclusive"))]
        needed = {a for c in rules if not c.get("member") or c.get("require_member")
                  or t.owner in selection.targets(c["member"]) for a in c.get("actions", [c.get("action")])}
        audit = audit or "audit" in needed
        if t.complete:
            continue
        reviews += int((t.validator or "review" in needed) and (t.id, "review") not in covered)
        if t.delivery_kind:
            continue
        previous, group = None, []
        for a in (*packets.TDD, "test", "run", "investigate"):
            if a not in needed or (t.id, a) in covered:
                previous = None
                continue
            current = [c for c in rules if c.get("action", a) == a and a in c.get("actions", [a])
                       and (not c.get("member") or c.get("require_member") or t.owner in selection.targets(c["member"]))]
            members = [selection.targets(c["member"]) for c in current if c.get("require_member") and c.get("member")]
            role = members[0] if members else (t.owner,)
            current = [c for c in current if not c.get("preference") or c.get("requires_actual") or c.get("exclusive")]
            hosts = {selection._host(c["host"]) for c in current if "host" in c}
            require(len(hosts) <= 1, "同一动作指定的入口冲突。")
            host = next(iter(hosts), request["host"])
            aliases = request.get("aliases", {}) if host == request["host"] else {}
            require(selection._combine(current, host, aliases) is not None, "同一动作指定的配置冲突。")
            unit = (role, host)
            if (a not in packets.TDD or previous != unit or request.get("step_control") is False
                    or selection._combine(group + current, host, aliases) is None):
                work += 1
                group = []
            previous, group = unit, group + current
    reviews += int(bool(audit) and (GOAL, "audit") not in covered)
    return work, reviews


def _reserve(state, task, request, writing):
    """Submission quota is its own axis. Real commands still debit task WU atomically."""
    rows = list(state.dispatches.values())
    review = request["actions"][0] in SIGN
    snapshot = request.get("immutable_snapshot")
    if snapshot is not None:
        require(not writing and isinstance(snapshot, str) and len(snapshot) == 64 and
                all(c in "0123456789abcdef" for c in snapshot), "只读快照证明无效。")
    d._holds(state, writing, request.get("resources", ()), immutable_snapshot=snapshot)
    require(not state.running or snapshot and not request.get("resources"), "当前工作区仍有命令在途。")
    scope = sorted(state.tasks[task].scopes) if task != GOAL else [GOAL]
    prior = [x for x in rows if (x["task"] == task or scope and x["scope"] == scope)
             and set(x["actions"]).intersection(request["actions"])]
    require(not any(x["state"] in LIVE for x in prior if writing or review), "同一动作仍在途。")
    if len(prior) >= 2:
        require(not prior[-1].get("failure") or prior[-1].get("failure") != prior[-2].get("failure"),
                "同因连续失败两次，先修复阻塞条件。")
    retry = request.get("retry_of")
    if retry:
        require(prior and prior[-1]["id"] == retry and prior[-1]["state"] not in LIVE, "重派未绑定已核清的原委派。")
    rule = state.dispatch_constraints.get(GOAL, {})
    if rule.get("pilot"):
        require(sum(r["state"] in LIVE for r in rows) < 3, "试点并发已满。")
        if ((writing or review) and prior
                and prior[-1]["state"] in ("failed", "rejected", "stopped", "blocked")):
            require(retry == prior[-1]["id"], "试点重派必须指回原委派。")
        if retry:
            require(not any(r.get("retry_of") for r in prior), "该动作已自动重派一次。")
        used = sum(r["state"] != "unsent" for r in rows)
        work, reviews = _pilot_remaining(state, rows, request)
        explicit = rule.get("reserve", 0) - int(review) - sum(
            x["actions"][0] in SIGN and x["state"] != "unsent" for x in rows)
        require(used + 1 + work + max(reviews, explicit) <= 8, "试点无法容纳硬指定步骤与必要复核，请保留分配并回退。")
    return scope


def _admit(ctx, state, request, facts, ident):
    from . import checks, packets, selection
    task = request["task"]
    actions = request["actions"]
    require(state.goal["status"] == "active" and not state.unknown_events and not state.recovery_errors,
            "目标不活跃或账本存在异常。")
    require(state.plan.get("frozen") and d._graph(state) and not graph_contract.structural_problems(state),
            "委派需要有效冻结图。")
    require(task == GOAL or task in state.tasks and state.tasks[task].active, "任务未启用。")
    for k, v in (("graph_digest", d._graph(state)), ("goal_seq", state.goal_seq), ("revision", d.revision(state, task))):
        require(request.get(k, v) == v, "请求绑定的版本已变化。")
    operations.require_settled(state)
    require(d.valid_upstream(state, request), "无法验证上游委派或依据存在争议。")
    control.require_holder(ctx, state)
    for phase in actions:
        d.require_action(state, phase, task)
    effective = dict(request, **facts)
    rules = [c for r in d._constraints(state, task) for c in r.get("constraints", [])]
    choice = selection.select(effective, rules)
    require(choice["actions"] == actions, "步骤与最终配置不符。")
    effective["host"] = choice["host"]
    writing = choice["mode"] != "read-only" and actions != ["investigate"]
    review = actions[0] in SIGN
    checks.annotate(ctx.project, state)
    if task == GOAL:
        require(actions == ["audit"] and all(t.complete for t in state.active_tasks()), "终审前置未齐。")
    else:
        item = state.tasks[task]
        if not writing:
            graph_contract.require_ready(state, task, "done" if review else "investigate")
            if review:
                require(item.state in ("done", "accepted") and item.owner != choice["member"]
                        and (not item.validator or item.validator == choice["member"]), "审核对象或身份不合格。")
        else:
            require(choice["mode"] == "runner" or item.owner == choice["member"]
                    or actions == ["test"] and choice["member"].endswith("_designer"), "无任务写权限。")
            phase = actions[0]
            charge = graph_contract.command_action(state, task, "tdd.red" if phase == "red" else "run")
            graph_contract.require_ready(state, task, charge)
            if phase in ("green", "implement", "affected"):
                d._steps(ctx.project, state, {"task": task, "id": ident, "actions": actions}, phase)
            commands = sum(a in ("red", "green", "affected", "run") for a in actions)
            left = graph_budget.status(state)["tasks"][task]["remaining"]
            require(left["work_units"] >= commands and left["revalidations"] >= commands - int(charge == "implementation"),
                    "剩余额度不足以执行全部命令。")
    scope = _reserve(state, task, effective, writing)
    deadline = min((x for x in (request.get("deadline_at"), d._deadline(state, task)) if x), default=None)
    require(not deadline or now_iso() < deadline, "请求已到期。")
    identity = d._identity(ctx, state)
    binding = dict(task=task, key=request["key"], id=ident, revision=d.revision(state, task),
                   graph_digest=d._graph(state), epoch=d._epoch(state), deadline_at=deadline,
                   control=state.control.get("seq"), criteria=state.binding_seqs,
                   purpose=request.get("purpose", actions[0]), upstream=request.get("upstream", []),
                   resources=request.get("resources", []), retry_of=request.get("retry_of"),
                   writing=writing, scope=scope, **identity)
    if facts.get("immutable_snapshot"):
        binding["immutable_snapshot"] = facts["immutable_snapshot"]
    binding["snapshot"] = d._review_stamp(ctx, state, task)
    # The text contains only a digest for the machine-local identity; no raw session handles.
    prompt = packets.payload(ctx, state, effective, choice, ident)
    restrictions = [dict(deny=r.get("deny", []), reason=r["reason"]) for r in d._constraints(state, task)]
    prompt += "\n" + canonical_json(dict(binding=graph_budget.digest(binding), deadline_at=deadline,
                                           constraints=restrictions, requested=choice["requested"]))
    if task == GOAL:
        size = len(prompt.encode("utf-8"))
        receipt = dict(bytes=size, estimated_tokens=(size + 3) // 4, limit=12000, payload_sha256=sha256_text(prompt))
        require(receipt["estimated_tokens"] <= receipt["limit"], "终审包超限。")
    else:
        receipt = graph_contract.context_receipt(state, task, prompt)
    return dict(binding, **choice, context=receipt, payload_sha256=receipt["payload_sha256"]), prompt


def start(ctx, request, *, host_facts=None):
    """Grants one *claim*. JSON cannot authorize host observations or isolation."""
    operator(ctx)
    ctx.active_goal_required()
    _subset(request, REQUEST)
    require(all(isinstance(request.get(k), str) and request[k].strip() for k in ("key", "task", "host", "member"))
            and d._words(request.get("actions")) and request["actions"] and d._words(request.get("resources", []))
            and d._words(request.get("upstream", [])), "缺少请求键、任务、成员、宿主或动作。")
    require(set(request["actions"]) <= d.ACTIONS and len(request["actions"]) == len(set(request["actions"])),
            "不支持或重复的动作。")
    if request.get("deadline_at") is not None:
        d._time(request["deadline_at"])
    require(isinstance(host_facts or {}, dict) and not (set(host_facts or {}) & REQUEST),
            "宿主证据不得改写委派身份、动作或请求参数。")
    summary = graph_budget.digest([request, host_facts or {}])
    current, result = None, {}

    def check(state):
        nonlocal current
        current = state
        for row in state.dispatches.values():
            if row["key"] == request["key"]:
                require(row["request_digest"] == summary, "同键不同内容。")
                d._current(ctx, state, row)
                raise _Existing(row)

    def prepare(seq, prev):
        row, text = _admit(ctx, current, request, host_facts or {}, "D%d" % seq)
        result.update(row, granted=True, payload=text, state="claimed")
        return dict(row, request_digest=summary), lambda: None

    try:
        ctx.append("dispatch.started", None, prepare, expect=check)
    except _Existing as exc:
        return dict(exc.row, granted=False)
    return result


def record(ctx, ident, facts, *, verified=False, once=False):
    """Only a trusted in-process adapter can submit verified evidence, never a JSON field."""
    operator(ctx)
    ctx.goal_required()
    items = facts if isinstance(facts, list) else [facts]
    require(items, "空事实列表。")
    for f in items:
        _subset(f, FACT)
        require(isinstance(f.get("kind"), str), "缺少派发事实类型。")
        require(f.get("kind") not in ("sending", "submitted") or verified, "只能由受控发送入口声明提交。")
    records = [dict(f, verified=verified) for f in items]
    data = {"id": ident, "goal_seq": ctx.state().goal_seq, "facts": records}

    def check(state):
        historical = ident in state.dispatch_archive
        row = state.dispatch_archive.get(ident) if historical else state.dispatches.get(ident)
        require(row, "找不到原委派。")
        if historical:
            require(all(f["kind"] in d.INFO for f in items), "已结束的委派不再接受新动作。")
            data["goal_seq"] = row["goal_seq"]
        d._match(ctx, state, row, historical)
        proposed = d._facts(row, records)
        if (row.get("disputed") and proposed.get("disputed") != row["disputed"] and not verified):
            raise GTError("不可信事实不能撤销争议。")
        if row == proposed:
            require(not once, "提交权已经使用。")
            raise _Existing(row)
        for f in items:
            require(f.get("host", row["host"]) == row["host"] and f.get("member", row["member"]) == row["member"],
                    "宿主或成员身份不符。")
        if proposed.get("instance") and not historical and not all(f["kind"] in d.INFO for f in items):
            require(not any(x["id"] != ident and x.get("instance") == proposed["instance"]
                            and x["state"] in LIVE for x in state.dispatches.values()), "实例正在其他委派使用。")
        if any(f.get("kind") in ("sending", "accepted", "running") for f in items):
            d._current(ctx, state, row)
            control.require_holder(ctx, state)
            d._time_guard(ctx, state, row["task"], row.get("deadline_at"))

    try:
        ctx.append("dispatch.fact", data, expect=check)
    except _Existing as exc:
        return exc.row
    fresh = ctx.state(refresh=True)
    return fresh.dispatches.get(ident) or fresh.dispatch_archive[ident]


def submit(ctx, claim, send):
    """Final in-process send gate. A lost response never reissues a send, even after a restart.

    A transport requiring revocation at acceptance must additionally route receiver
    admission through record(accepted) before executing any action.
    """
    require(claim.get("granted") and isinstance(claim.get("payload"), str), "缺少首次提交权。")
    state, payload = ctx.state(refresh=True), claim["payload"]
    row = state.dispatches.get(claim.get("id"))
    require(row and row["state"] == "claimed" and sha256_text(payload) == row["payload_sha256"],
            "派发已使用或实发内容已变化。")
    announcement = _brief(state, [dict(row, state="submitted")])
    # Reserve one attempt. Exceptions or a lost reply never become evidence of submission.
    record(ctx, row["id"], {"payload_sha256": row["payload_sha256"], "kind": "sending"},
           verified=True, once=True)
    latest = ctx.state(refresh=True)
    result = latest.dispatches.get(row["id"])
    require(result and result["state"] == "sending", "发送资格已失效。")
    control.require_holder(ctx, latest)
    d._current(ctx, latest, result)
    response = send(dict(result, announcement=announcement), payload)
    require(response is not False, "发送结果未确认，按原委派号核清。")
    record(ctx, row["id"], {"payload_sha256": row["payload_sha256"], "kind": "submitted"}, verified=True)
    return response


def _brief(state, rows):
    from .pm import brief
    return brief(dict(row, title=getattr(state.tasks.get(row["task"]), "title", ""),
                      temporary=row["actions"] == ["investigate"]) for row in rows)


def status(ctx):
    state = ctx.goal_required()
    ident = ctx.args.id
    if ident:
        require(ident in state.dispatches or ident in state.dispatch_archive, "找不到委派。")
        return state.dispatches.get(ident) or state.dispatch_archive[ident]
    rows = list(state.dispatches.values())
    return {"dispatches": rows, "constraints": state.dispatch_constraints,
            "active": [x["id"] for x in rows if x["state"] in LIVE],
            "used": sum(x["state"] != "unsent" for x in rows), "problems": d.problems(state)}


def _session(ctx):
    operator(ctx)
    args = ctx.args
    state = ctx.goal_required()
    lease = state.lease or {}
    identity = d._identity(ctx, state)
    if args.sub == "claim":
        require(state.goal["status"] == "active" and args.holder.strip(), "目标或持有者无效。")
        if lease.get("status") == "active":
            require(lease.get("kind") == "session" and lease.get("holder") == args.holder and
                    lease.get("host") == args.host and all(lease.get(k) == v for k, v in identity.items()),
                    "目标已有推进者。")
            return lease
        data = dict(identity, epoch=lease.get("epoch", 0) + 1, mode="session", kind="session",
                    host=args.host, holder=args.holder)
        event = "loop.lease"
    else:
        require(lease.get("kind") in ("session", "persistent") and lease.get("status") == "active"
                and lease.get("holder") == args.holder and lease["epoch"] == args.epoch
                and all(lease.get(k) == v for k, v in identity.items()), "原持有者或 epoch 不符。")
        data = dict(epoch=args.epoch, outcome="handoff")
        event = "loop.lease.end"

    def check(current):
        require(current.lease == state.lease and not current.running, "推进者已改变或有命令未结算。")
        require(not any(not r.get("settled") for r in current.reservations), "原批处理仍有未结预留。")
        operations.require_settled(current)
        d._holds(current, writing=True)

    ctx.append(event, data, expect=check)
    return data


def cmd(ctx):
    sub = ctx.args.sub
    text = None
    if sub == "amend":
        result = amend(ctx, _read(ctx))
    elif sub == "start":
        result = start(ctx, _read(ctx))
    elif sub == "record":
        state = ctx.goal_required()
        old = _brief(state, [status(ctx)])
        result = record(ctx, ctx.args.id, _read(ctx))
        current = _brief(state, [result])
        text = current if old != current else ""
    elif sub in ("claim", "release"):
        result = _session(ctx)
    else:
        result = status(ctx)
        rows = [result] if ctx.args.id else result["dispatches"]
        text = _brief(ctx.state(), rows)
        if not ctx.args.id:
            text = "\n".join(filter(None, [text, *result["problems"]])) or "暂无委派。"
    out(ctx, canonical_json(result) if text is None else text, result)
    return EXIT.ok


def register(add, oper):
    group = add("dispatch", None, "登记受管委派、约束与对账").add_subparsers(dest="sub")
    for verb in ("amend", "start", "record"):
        p = add(verb, cmd, "登记指令、领取委派或按原号对账", group)
        if verb == "record":
            p.add_argument("id")
        p.add_argument("--file", required=True)
    p = add("status", cmd, "查看原号、在途与争议", group)
    p.add_argument("id", nargs="?")
    p = add("claim", cmd, "登记普通会话推进者", group)
    p.add_argument("--holder", required=True)
    p.add_argument("--host", required=True)
    p = add("release", cmd, "在途核清后移交普通会话", group)
    p.add_argument("--holder", required=True)
    p.add_argument("--epoch", type=int, required=True)
    p = add("withdraw", operations.cmd_withdraw, "明确撤回未曾派发的操作", oper)
    p.add_argument("operation", metavar="OP")
    p.add_argument("--reason", required=True)
