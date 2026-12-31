"""Project-local candidate advice. The ledger owns identity, the Markdown can be rebuilt."""
from __future__ import annotations

import os
from tempfile import NamedTemporaryFile

from .context import out
from .graph_budget import digest
from .util import EXIT, GTError


class _Replay(Exception):
    """Stop before the journal is prepared if another writer already recorded this candidate."""


def _candidate(state, args):
    actions = [item.strip() for item in args.action or []]
    if len(actions) > 3:
        raise GTError("每次最多 3 条改进（--action）。")
    if not args.observation.strip() or not all(actions):
        raise GTError("观察和改进不得为空。")
    if (args.ref is None) != (args.result is None):
        raise GTError("--ref 与 --result 必须成对使用。")
    task = args.task
    if args.source is not None:
        receipt = state.receipts.get(args.source)
        if not receipt or args.source in state.retired or receipt.get("invalid") or receipt.get("manual"):
            raise GTError("--source 需要本目标有效的执行回执编号。")
        source_task = receipt.get("task") or "@goal"
        if task is not None and task != source_task:
            raise GTError("来源回执不属于指定任务。")
        task = source_task
    if args.ref is not None:
        original = next((r for r in state.reflections if r["seq"] == args.ref), None)
        if not original or (task is not None and task != original.get("task", "@goal")):
            raise GTError("--ref 需要本目标同一对象的反思序号。")
        task = original.get("task", "@goal")
    if task is not None and task != "@goal" and task not in state.tasks:
        raise GTError("未知反思对象。")
    task = task or "@goal"
    revision = state.plan["revision"]
    actions = list(dict.fromkeys(actions))
    key = digest([state.goal_seq, task, revision, state.binding_seqs, args.source or args.observation.strip(),
                  sorted(actions), args.ref, args.result])
    return dict(key=key, goal=state.goal["id"], goal_seq=state.goal_seq, task=task, revision=revision,
                source=args.source, observation=args.observation, kind=args.kind, cause=args.cause,
                actions=actions, rollback=args.rollback, ref=args.ref, result=args.result, round=state.round)


def _section(event, marker):
    data = event["data"]
    lines = ["", "## %s · 第 %d 轮 · %s · #%d" % (
        event["ts"][:10], data["round"], data["kind"], event["seq"]),
        "", "- 对象 %s / %s · r%d" % (data["goal"], data["task"], data["revision"])]
    if data.get("ref"):
        lines.append("- 复验 #%d · %s" % (data["ref"], data["result"]))
    for field, label in (("source", "来源"), ("observation", "观察"), ("cause", "待验证原因"), ("rollback", "撤回条件")):
        if data.get(field):
            lines.append("- %s　%s" % (label, " ".join(data[field].splitlines())))
    lines.append("- 改进（候选）" if data["actions"] else "- 改进　无（no_finding）")
    lines.extend("  %d. %s" % (i, " ".join(a.splitlines())) for i, a in enumerate(data["actions"], 1))
    return ("\n".join(lines) + "\n").encode("utf-8") + marker + b"\n"


def _repair(project):
    """Backfill missing entries, preserving manual notes and their original line endings."""
    path = project.state / "loop-review.md"
    with project._lock():
        if path.is_symlink():
            raise GTError("反思记录不能是符号链接。", code=EXIT.blocked)
        original = path.read_bytes() if path.exists() else b""
        present, additions = set(original.splitlines()), []
        for event in project.events():
            if event["type"] != "reflect" or not event["data"].get("key"):
                continue  # Older, unmarked entries stay in the manual part.
            marker = ("<!-- gt-reflect %d %s -->" % (event["seq"], digest(event))).encode()
            if marker not in present:
                additions.append(_section(event, marker))
        if additions:
            with NamedTemporaryFile(dir=project.state, delete=False) as pending:
                pending.write(original)
                pending.writelines(additions)
            try:
                os.replace(pending.name, path)
            finally:
                if os.path.exists(pending.name):
                    os.unlink(pending.name)


def record(ctx):
    candidate = _candidate(ctx.goal_required(), ctx.args)

    def check(current):
        fresh = _candidate(current, ctx.args)
        if fresh != candidate:
            raise GTError("反思对象或修订已变化，请重新核对。", code=EXIT.conflict)
        for item in current.reflections:
            if item.get("key") == candidate["key"]:
                raise _Replay(item)

    try:
        event = ctx.append("reflect", candidate, expect=check)
        entry = dict(candidate, seq=event["seq"], ts=event["ts"])
    except _Replay as replay:
        entry = replay.args[0]
    try:
        _repair(ctx.project)
    except OSError as exc:
        raise GTError("反思已入账，补档失败，请重试原命令（%s）。" % exc, code=EXIT.blocked) from exc
    out(ctx, "反思 #%d 已记录到 .goal-teams/loop-review.md（%d 条候选）。" %
        (entry["seq"], len(entry["actions"])), entry)
    return EXIT.ok
