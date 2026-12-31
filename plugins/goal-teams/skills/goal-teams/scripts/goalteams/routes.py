"""Route table: which rule files the Lead reads and who to staff, per routing fact.

``policy.py`` decides the gates; this module only maps routing facts to rule files and members and
keeps the legacy ``--size`` vocabulary working. tools/check.py verifies that SKILL.md shows the same
rule files and that every route stays inside its context budget.
"""

from __future__ import annotations

from typing import Any, Dict, List

from . import policy

SIZES = policy.LEGACY_SIZES
MODES = policy.MODES

# Rule files by mode (what the Lead reads besides SKILL.md); add-ons by domain or phase.
BASE_RULES: Dict[str, List[str]] = {
    "discussion": [],
    "direct": list(policy.RULE_FILES["work"]),
    "tracked": list(policy.RULE_FILES["work"]) + list(policy.RULE_FILES["tracked"]),
}
BASE_RULES["small"] = BASE_RULES["direct"]
BASE_RULES["medium"] = BASE_RULES["large"] = BASE_RULES["tracked"]
ADDON_RULES = {"ui": policy.RULE_FILES["ui"][0], "agent": policy.RULE_FILES["agent"][0],
               "release": policy.RULE_FILES["release"][0]}

GATE_TEXT = policy.GATE_TEXT
FILE_BUDGETS = {
    "SKILL.md": 2863, "rules/work.md": 4096, "rules/tracked.md": 6144,
    "rules/release.md": 4500, "rules/ui.md": 6000, "rules/agent-dev.md": 4500,
}
BASE_BYTES = {"discussion": 2863, "direct": 6601, "tracked": 11545}

ESCALATION_SIGNALS = [
    "公共 API / 数据结构 / 迁移（--impact migration 或 --risk high）",
    "认证、支付、安全或个人数据（--risk high）",
    "外部写入（push、PR、发布、部署、数据库）：先 gt auth grant",
    "UI 视觉工作（--domain ui）",
    "用户要求计划、团队分工、并行、跨轮跟踪或发布（--mode tracked）",
]


def rule_sizes(skill, mode, rules):
    from .util import EXIT, GTError
    # Only stat the selected files. Domain add-ons are charged separately from the base.
    base = ["SKILL.md", *BASE_RULES[mode]]
    known = set(base) | set(ADDON_RULES.values())
    if rules[:len(base)] != base or len(set(rules)) != len(rules) or set(rules) - known:
        raise GTError("规则路径未登记、重复或缺少必需项。", code=EXIT.blocked)
    sizes = {}
    for rel in rules:
        path = skill / rel
        if not path.is_file() or path.is_symlink() or path.parent.is_symlink():
            raise GTError("缺少可用的规则文件：" + rel, code=EXIT.blocked)
        sizes[rel] = path.stat().st_size
        if not 0 < sizes[rel] <= FILE_BUDGETS.get(rel, 0):
            raise GTError("安装版规则文件为空或超过字节上限：" + rel, code=EXIT.blocked)
    for key, limit in BASE_BYTES.items():
        files = ["SKILL.md", *BASE_RULES[key]]
        if all(f in sizes for f in files) and sum(sizes[f] for f in files) > limit:
            raise GTError("安装版基础规则超过路径字节上限。", code=EXIT.blocked)
    return sizes


def discussion(skill=None) -> Dict[str, Any]:
    facts = {"mode": "discussion", "size": "discussion", "rules": ["SKILL.md"], "team": [],
             "gates": {}, "needs_state": False}
    if skill:
        facts["bytes"] = sum(rule_sizes(skill, "discussion", facts["rules"]).values())
    return facts


def describe(mode: str, risk: str = "normal", domains: List[str] = (), impact: str = "behavior_change",
             phase: str = "development", user_requirements: List[str] = (),
             profile: Dict[str, Any] = None) -> Dict[str, Any]:
    """Routing facts for a goal: gates (with reasons), rule files, team."""
    if impact == "migration":
        risk = "high"
    spec = {"mode": mode, "risk": risk, "domains": list(domains) or ["code"], "impact": impact, "phase": phase,
            "user_requirements": list(user_requirements), "profile": profile}
    facts = policy.describe(spec)
    facts["size"] = policy.legacy_size(mode, risk)
    facts["flags"] = {"ui": "ui" in facts["domains"] or "desktop" in facts["domains"], "release": phase == "release",
                      "agent": "agent" in facts["domains"], "risk": risk}
    facts["needs_state"] = mode == "tracked"
    facts["user_requirements"] = list(user_requirements)
    return facts


def derive(size: str, ui: bool = False, release: bool = False, agent: bool = False,
           risk: str = "normal") -> Dict[str, Any]:
    """Legacy compatibility: a ``--size`` call expressed in the new dimensions."""
    if size not in SIZES:
        raise ValueError("size must be one of %s" % ", ".join(SIZES))
    legacy = policy.from_legacy(size, ui=ui, release=release, agent=agent, risk=risk)
    reasons: List[str] = []
    if size == "small" and (risk == "high" or release):
        reasons.append("small：%s，门禁按 %s 要求（mode 仍是 direct）" % (
            "高风险" if risk == "high" else "发布/外部写入", "高风险" if risk == "high" else "发布"))
    if size == "discussion" and (release or ui or agent):
        reasons.append("discussion 只给方案；若要执行，请重新判定")
    facts = describe(legacy["mode"], legacy["risk"], legacy["domains"], legacy["impact"], legacy["phase"])
    facts["requested_size"] = size
    facts["escalations"] = reasons
    facts["gates_list"] = [n for n, g in facts["gates"].items() if g["required"]]
    if size == "discussion":
        facts.update({"size": "discussion", "rules": [], "team": [], "gates_list": []})
    return facts


def cmd_preview(ctx):
    import json
    from pathlib import Path
    from .context import out
    from .util import EXIT, GTError
    try:
        request = json.loads(Path(ctx.args.file).read_text(encoding="utf-8"))
        if not isinstance(request, dict):
            raise ValueError("需要 JSON 对象")
        if ctx.args.command == "handoff":
            from .pm import handoff
            result = handoff(request, request.pop("existing", None))
        else:
            from .selection import plan
            result = plan(request)
    except (TypeError, AttributeError, ValueError, OSError, KeyError) as exc:
        raise GTError("预览输入无效：%s" % exc)
    out(ctx, json.dumps(result, ensure_ascii=False), result)
    return EXIT.ok
