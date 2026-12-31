"""A packet preview is not a capability. Real calls bind the selected protocol and exact action list."""
from __future__ import annotations

from . import graph_contract
from .util import EXIT, GTError, canonical_json

TDD = ("red", "implement", "green", "affected")
PHASES = ("investigate", "test", "impl", "review", "run", "audit") + TDD


def steps(state, task, member, phases=None, mode=None):
    """Limit even legacy role previews. Only an explicit ordered sequence may cross a phase boundary."""
    if mode is None:
        # Role ids are opaque. A suffix, task owner or validator is not a capability.
        if member and member.startswith("goal_"):
            from .selection import profile
            mode = profile(member)["mode"]
        elif phases:
            raise GTError("指定步骤前须选择已知成员。", code=EXIT.blocked)
        else:
            return ()  # Legacy unassigned tasks still support read-only graph previews.
    if not phases:
        if mode == "read-only":
            return ("review",)
        if mode == "runner":
            return (("green" if state.open_red(task.id) else "red") if task.tdd else "run",)
        if mode != "write":
            return ()
        if member and member.endswith("_designer"):
            return ("test",)
        if member != task.owner:
            return ()
        return TDD if task.tdd else ("implement", "affected") if task.kind == "code" else ("implement",)
    actions = tuple("implement" if p == "impl" else p for p in phases)
    if not all(p in PHASES for p in actions):
        raise GTError("未知派发步骤。")
    if actions == ("investigate",) and mode in ("runner", "read-only", "write"):
        return actions
    if len(actions) > 1 and (actions[0] not in TDD or
                             TDD[TDD.index(actions[0]):][:len(actions)] != actions):
        raise GTError("不能合并不连续的派发步骤。")
    allowed = {"read-only": ("review",), "runner": ("red", "green", "affected", "run"),
               "write": ("test", "run") + TDD}.get(mode, ())
    if member and member.endswith("_designer"):
        allowed = ("test",) if mode == "write" else ()
    if not all(p in allowed for p in actions):
        raise GTError("派发步骤与成员权限不符。", code=EXIT.blocked)
    if not task.tdd and any(p in ("red", "green") for p in actions):
        raise GTError("任务未指定 TDD。")
    return actions


def _audit(state, member):
    if member != "goal_completion_auditor":
        raise GTError("终审须由完成审计员独立核验。")
    return "只读核验当前目标、冻结图、交付物和全部适用证据，返回 pass/fail 及依据。\n" + canonical_json({
        "goal": state.goal["id"], "goal_seq": state.goal_seq, "member": member,
        "graph": (state.plan.get("graph") or {}).get("sha256"),
        "criteria": [c["id"] for c in state.goal.get("criteria", [])]}) + "\n"


def preview(ctx):
    """Preserve task readiness fields for consumers. Phase restrictions never grant extra privileges."""
    from . import render
    from .context import gt_command, _check_member, out
    state = ctx.goal_required()
    args = ctx.args
    phase = getattr(args, "phase", None)
    member = _check_member(args.for_)
    if args.id == "@goal":
        member = member or "goal_completion_auditor"
        if phase not in (None, "audit"):
            raise GTError("目标只支持 audit 步骤。")
        text = _audit(state, member)
        data = {"allowed_actions": ["audit"], "action_reasons": {"audit": []}, "reasons": []}
        receipt = None
    else:
        task = ctx.task(args.id)
        mode = None
        member = member or task.owner
        if args.for_ or phase or (member and member.startswith("goal_")):
            from .selection import profile
            mode = profile(member)["mode"]
        text = render.packet(state, task, gt_command(), str(ctx.project.root), member=member, phase=phase, mode=mode)
        data = graph_contract.readiness(state).get(task.id, {})
        if args.for_ or phase or mode in ("runner", "read-only"):
            selected = steps(state, task, member, [phase] if phase else None, mode)
            inspection = selected in (("review",), ("investigate",))
            gaps = [] if inspection or data.get("allowed_actions") else data.get("reasons", [])
            data.update(allowed_actions=list(selected) if inspection or data.get("allowed_actions") else [],
                        action_reasons={action: gaps for action in selected})
        receipt = None if graph_contract.structural_problems(state) else graph_contract.context_receipt(state, task.id, text)
    out(ctx, text.rstrip(), {"task": args.id, "member": member, "phase": phase, "packet": text,
                             "context_receipt": receipt, **data})
    return EXIT.ok


def payload(ctx, state, request, choice, dispatch_id):
    """Called under the dispatch lock, after checking native provenance, isolation and authorization."""
    from . import render, selection
    from .context import gt_command
    member = request["member"]
    raw = request["actions"]
    mode = choice["mode"]
    if not raw or not isinstance(raw, list) or choice["member"] != member or choice.get("actions") != raw:
        raise GTError("实际成员、入口或动作与选择不一致。")
    if request["task"] == "@goal":
        if raw != ["audit"] or mode != "read-only":
            raise GTError("终审步骤不允许写入。")
        text = _audit(state, member)
    else:
        task = state.tasks[request["task"]]
        actions = steps(state, task, member, raw, mode)
        text = render.packet(state, task, gt_command(), str(ctx.project.root), member=member,
                             phase=actions, mode=mode, dispatch_id=dispatch_id)
    protocol = selection.protocol(member, native_digest=request.get("native_digest"), mode=mode)
    return ((protocol + "\n\n") if protocol else "") + "委派 %s · 只执行下列步骤。\n%s" % (dispatch_id, text)
