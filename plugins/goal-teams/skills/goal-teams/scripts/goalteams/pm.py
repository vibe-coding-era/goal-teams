"""Small read-only PM projections. Never persist a second view of acceptance."""
from __future__ import annotations

import re

from .selection import profile
from .util import GTError, canonical_json, sha256_text

_PRIORITY = ("blocked", "failed", "stale", "pending_review", "in_progress", "pending")
_LABELS = {"sending": "提交结果待核", "claimed": "待提交", "accepted": "已接收", "signed": "已验收", "stopping": "已请求停止",
           "unsent": "未发送", "received": "已接收", "running": "执行中",
           "returned": "已返回，等待验证", "verified": "已验收", "blocked": "受阻", "failed": "失败",
           "rejected": "拒绝受理，未参与", "stopped": "已停止", "unknown": "状态待核"}
_UNKNOWN = (None, "", "unknown", "inherit")


def progress(rows):
    """Current approved parents (including cancelled obligations), one row per parent."""
    counts = {k: {"accepted": 0, "total": 0} for k in ("feature", "template", "adoption")}
    pending, seen = [], set()
    for row in rows:
        kind = row.get("delivery_kind")
        if kind not in ("feature", "template"):
            continue
        if row["id"] in seen:
            raise GTError("重复的交付项")
        seen.add(row["id"])
        accepted = row.get("status") == "accepted"
        counts[kind]["total"] += 1
        counts[kind]["accepted"] += int(accepted)
        if not accepted:
            pending.append(row)
        if kind == "template":
            for edge in row.get("consumers", []):
                counts["adoption"]["total"] += 1
                counts["adoption"]["accepted"] += int(accepted and edge.get("accepted") is True)
    def priority(item):
        status = item.get("status")
        return _PRIORITY.index(status) if status in _PRIORITY else 0
    def fraction(kind):
        return "{accepted}/{total}".format(**counts[kind])
    parts = [line % fraction(k) for k, line in (("feature", "功能 %s 通过"), ("template", "模板 %s 可用"),
                                               ("adoption", "实际采用 %s")) if counts[k]["total"]]
    text = "**PM** 更新　" + "，".join(parts) + "。" if parts else ""
    return {**counts, "open": sorted(pending, key=priority), "text": text}


def _plain(value):
    return re.sub(r"[*`<>\[\]\\]", "", " ".join(str(value).split()))


def _model(value):
    model = value.get("model") if isinstance(value, dict) else value
    return _plain(model) if model not in _UNKNOWN else ""


def announcement(row):
    """Only current facts. A returned artifact is not an accepted one."""
    member = row["member"]
    label = "PM" if member in ("lead", "pm") else profile(member)["display"]
    status = row.get("status", row.get("state", "unknown"))
    task, number = _plain(row.get("task", "")), _plain(row.get("id", ""))
    identity = " · ".join(x for x in (task, number[-8:]) if x)
    detail = "（%s）" % identity if identity else ""
    who = "**%s**%s" % (label, detail)
    title = _plain(row.get("title", ""))
    if row.get("self_review") or member in ("lead", "pm"):
        return "**PM** 兼任%s，本项为自评。" % (who if label != "PM" else "执行者" + detail)
    if status in ("submitted", "dispatched", "resubmitted"):
        text = "**PM** 正在安排成员 %s %s" % (who, title)
    elif status == "planned":
        return "**PM** 计划安排 %s %s。" % (who, title)
    elif status == "rejected" and row.get("reviewed_seq"):
        text = "%s 未通过验证" % who
    elif row.get("disputed"):
        text = "%s 有未决争议，暂停签收" % who
    else:
        text = "%s %s" % (who, _LABELS.get(status, "状态待核"))
    requested = _model(row.get("requested"))
    observed = _model(row.get("observed"))
    if requested and observed and observed not in (requested, row.get("canonical")):
        text += "，请求 **%s**，实际为 **%s**" % (requested, observed)
    elif status in ("submitted", "dispatched", "resubmitted"):
        if observed:
            text += "，宿主确认使用 **%s**" % observed
        else:
            text += ("，已请求 **%s**" % requested if requested else "，继承宿主设置") + "，运行型号待确认"
    if row.get("temporary"):
        text += "，临时调查不作独审"
    return text.strip() + "。"


def brief(rows):
    """Batch one line per instance. An identical model readback isn't a new update."""
    latest = {}
    for row in rows:
        key = row.get("id") or ("plan", len(latest))
        if key in latest and row.get("seq", 0) < latest[key].get("seq", 0):
            continue
        if row.get("readback_only") and _model(row.get("requested")) == _model(row.get("observed")):
            continue
        latest[key] = row
    return "\n".join(announcement(row) for row in latest.values())


_HANDOFF = ("id", "workspace", "screen", "goal", "correction", "boundary", "deadline", "pending", "accept")
_SECRET = re.compile(r"(?i)(?:secret|api[_ -]?key|token|password|bearer|密码|密钥)\s*[:= ]\s*\S+")


def handoff(data, existing=None):
    """Accept approved summaries, never clipboard contents, paths, raw prompts or attachments.

    A recipient can supply the previous digest by ID to catch replays. No execution or transport.
    """
    summary = {}
    for key in _HANDOFF:
        value = data.get(key)
        if not isinstance(value, str) or not value.strip() or len(value) > 256:
            raise GTError("人工交接缺少有效摘要字段 " + key)
        if _SECRET.search(value) or re.search(r"(?:[/\\]|@|://|[\r\n])", value):
            raise GTError("交接内容需先脱敏")
        summary[key] = value
    digest = sha256_text(canonical_json(summary))
    prior = (existing or {}).get(summary["id"])
    if prior is not None and prior != digest:
        raise GTError("交接编号内容冲突，暂停核实")
    return {"summary": summary, "digest": digest, "duplicate": prior is not None, "sent": False,
            "foreground_paused": data.get("foreground_paused") is True,
            "cancel_requested": data.get("cancel_requested") is True,
            "backend_stopped": data.get("backend_stopped") is True,
            "external_result": data.get("external_result") if data.get("external_result") in
            ("confirmed", "absent") else "unknown"}
