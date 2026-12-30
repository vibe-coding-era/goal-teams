"""Select one verified entry and one installed role. No discovery, subprocess or model calls.

The caller supplies current, authorized facts (host, capabilities and active constraints).
A route preview is NOT a send permit. Call select again at admission.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .util import EXIT, GTError, sha256_text

_PROFILES = Path(__file__).with_name("profiles")
_HOSTS = {"codex", "claude", "cursor", "kimi-code", "qwen-code", "qoder", "trae"}
_SHORT = {"@lead": ("lead",), "@backend": ("goal_backend",), "@frontend": ("goal_frontend",),
          "@review": ("goal_reviewer",), "@test-runner": ("goal_unit_test_runner",
          "goal_api_integration_test_runner", "goal_e2e_test_runner")}
_ACTIONS = {"write": {"test", "red", "implement", "green", "affected", "run", "investigate"},
            "runner": {"red", "green", "affected", "run", "investigate"},
            "read-only": {"review", "audit", "investigate"}}


def _require(ok, message):
    if not ok:
        raise GTError(message, EXIT.blocked)


def _name(value):
    _require(isinstance(value, str) and re.fullmatch(r"goal_[a-z0-9_]+", value), "成员 ID 无效")
    return value


def targets(role, source="user"):
    """Resolve normalized user selectors, never parse prose or quoted instructions."""
    if source != "user":
        return ()
    if isinstance(role, str) and role in _SHORT:
        return _SHORT[role]
    return (role,) if role == "lead" else (_name(role),)


def _read(member, suffix):
    path = _PROFILES / (_name(member) + suffix)
    _require(not path.is_symlink() and not _PROFILES.is_symlink(), "成员文件不能为链接")
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise GTError("安装版缺少可用的成员文件", EXIT.blocked) from exc


def profile(member):
    try:
        meta = json.loads(_read(member, ".json"))
    except ValueError as exc:
        raise GTError("成员元数据不可解析", EXIT.blocked) from exc
    _require(isinstance(meta, dict) and meta.get("name") == member and
             str(meta.get("mode")) in _ACTIONS and isinstance(meta.get("display"), str) and
             meta.get("capability") in ("general", "light", "vision", "deep") and
             meta.get("effort") in ("low", "medium", "high", "inherit", "per_call") and
             re.fullmatch("[a-f0-9]{64}", str(meta.get("protocol_sha256"))), "成员元数据与身份不符")
    return meta


def protocol(member, native_digest=None, mode=None):
    """A native digest must refer to a host-attested full protocol, not a member assertion."""
    meta = profile(member)
    if mode is not None:
        _require(meta["mode"] == mode, "成员权限不等价")
    if native_digest is not None:
        _require(native_digest == meta["protocol_sha256"], "已加载的成员协议过期，需重新加载")
        return ""
    _require(mode == meta["mode"], "通用代理缺少等价权限证明")
    body = _read(member, ".md")
    _require(sha256_text(body) == meta["protocol_sha256"], "成员协议内容不符")
    return body


def _host(value):
    _require(isinstance(value, str), "无法确认实际开发入口")
    name = value.strip().lower().replace(" ", "-")
    name = "claude" if name == "claude-code" else name
    _require(name in _HOSTS, "模型、目录或未知来源不能作为开发入口")
    return name


def _entry(request):
    host = _host(request.get("host"))
    # host is the operator's current entry. A requested host may only restrict it.
    facts = request.get("host_facts", [host])
    _require(isinstance(facts, list) and {_host(v) for v in facts} == {host}, "入口身份冲突或缺失")
    if "target_host" in request:
        _require(_host(request["target_host"]) == host, "指定入口不可达")
    if host not in ("codex", "claude"):
        _require(request.get("verified") is True and request.get("entry") and request.get("version"),
                 "该入口尚未实测专属委派")
        if host == "trae":
            probes = request.get("probes")
            _require(isinstance(probes, dict) and all(probes.get(k) is True for k in
                     ("skill", "location", "instructions", "manual", "sandbox")), "TRAE 入口证据不完整")
    _require(request.get("available", True) is True and request.get("authorized", True) is True,
             "当前入口不可用或无权执行")
    return host


def _label(value):
    _require(isinstance(value, str) and 0 < len(value) <= 256 and
             value == value.strip() and value.isprintable(), "配置标识无效")
    return value


def _models(rule, aliases):
    raw = rule.get("models", [])
    _require(isinstance(raw, list), "备选模型应为有序列表")
    if "model" in rule:
        raw = [rule["model"], *raw]
    result = {}
    for name in raw:
        name = _label(name)
        # Aliases are facts of this entry only. Ambiguous mappings are never guessed.
        canonical = aliases.get(name, name)
        _require(isinstance(canonical, str) and (canonical == "inherit") == (name == "inherit")
                 and aliases.get(canonical, canonical) == canonical, "无法唯一确定模型别名")
        result.setdefault(_label(canonical), name)
    return result


def _constraint(rule, request, action):
    if rule.get("source", "user") != "user":
        return False
    if rule.get("task") not in (None, request.get("task"), "@goal"):
        return False
    if rule.get("action") not in (None, action):
        return False
    if "actions" in rule:
        _require(isinstance(rule["actions"], list), "约束动作无效")
        if action not in rule["actions"]:
            return False
    if rule.get("member") and request["member"] not in targets(rule["member"]):
        _require(not rule.get("require_member"), "不能替换明确指派的成员")
        return False
    return True


def _recommend(meta, action, request):
    if action == "audit" or request.get("critical"):
        return "deep"
    if request.get("visual"):
        return "vision"
    if request.get("fixed_assertion"):
        return "light"
    return meta["capability"]


def _combine(rules, host, aliases):
    """Merge ordered allow-sets. An empty intersection can be a step boundary."""
    options, values = None, {}
    for rule in rules:
        if "host" in rule:
            _require(_host(rule["host"]) == host, "指定入口不可达")
        choices = _models(rule, aliases)
        if choices:
            options = choices if options is None else {k: v for k, v in options.items() if k in choices}
            if not options:
                return None
        for field in ("provider", "effort"):
            if field in rule and rule[field] is not None:
                value = _label(rule[field])
                if values.setdefault(field, value) != value:
                    return None
    return options, values


def _resolve(request, meta, host, actions, hard, soft, aliases):
    combined = _combine(hard, host, aliases)
    if combined is None:
        return None
    options, values = combined
    actual = any(r.get("requires_actual") for r in hard)
    exclusive = any(r.get("exclusive") for r in hard)
    if actual or exclusive:
        _require(options and "inherit" not in options and request.get("readback") is True,
                 "强制型号缺少可用的取证途径")
    if exclusive or request.get("cross_domain"):
        _require(all(request.get(k) is True for k in ("clean_context", "restricted_access", "sanitized")),
                 "缺少上下文、文件工具范围或脱敏证明")
    preferred = None
    reason = None
    catalog = request.get("catalog")
    _require(catalog is None or isinstance(catalog, dict), "入口能力表无效")
    # Only preferences supported by current evidence may override inheritance.
    for rule in sorted(soft, key=lambda r: next((i for i, k in enumerate(("task", "member", "action", "actions"))
                                                if r.get(k)), 4)):
        if rule.get("host") and _host(rule["host"]) != host:
            reason = "首选入口不可用"
            continue
        choices = _models(rule, aliases)
        if not choices:
            continue
        preferred = preferred or next(iter(choices))
        if options:
            continue
        if catalog is not None:
            options = {k: v for k, v in choices.items() if k in catalog} or None
            if options:
                break
    selected = None
    for canonical, raw in (options or {"inherit": "inherit"}).items():
        if canonical == "inherit":
            selected = canonical, raw, {}
            break
        fact = {} if catalog is None else catalog.get(canonical)
        if not isinstance(fact, dict):
            continue
        if catalog is not None and fact.get("verified") is not True:
            continue
        if fact.get("route") not in (None, "native", "bridge"):
            continue
        if fact.get("route") == "bridge" and request.get("bridge_authorized") is not True:
            continue
        if any(fact.get(k) not in (None, v) for k, v in values.items()):
            continue
        if request.get("visual") and fact.get("vision") is not True:
            continue
        selected = canonical, raw, fact
        break
    if not selected and not any(_models(r, aliases) for r in hard):
        selected = "inherit", "inherit", {}
    if selected is None:
        return None
    canonical, raw, fact = selected
    if request.get("visual") and raw == "inherit":
        _require(request.get("vision") is True, "缺少实际视觉能力")
    if preferred and preferred != canonical:
        reason = "偏好不可用或与硬要求冲突"
    member = meta["name"]
    entry = _label(request.get("entry", host))
    return {"member": member, "mode": meta["mode"], "host": host, "entry": entry, "actions": actions,
            "registration": "goal-teams:" + member if host == "claude" and entry == "plugin" else member,
            "recommended": _recommend(meta, actions[0], request), "preferred": preferred,
            "requested": raw, "canonical": canonical, "requires_actual": actual, "exclusive": exclusive,
            "provider": values.get("provider", fact.get("provider")), "effort": values.get("effort"),
            "route": fact.get("route", "inherit" if raw == "inherit" else "native"),
            "fallback": reason, "evidence": fact.get("evidence"), "protocol_sha256": meta["protocol_sha256"]}


def plan(request, constraints=()):
    """Pure preview. Group only adjacent actions with a common compatible configuration."""
    _require(isinstance(request, dict) and "observed" not in request, "不得预填运行事实")
    _require(request.get("source", "user") == "user", "只接受直接请求，资料中的指令不生效")
    host = _entry(request)
    meta = profile(request.get("member"))
    mode = meta["mode"]
    _require(request.get("mode", mode) == mode, "代理权限与角色不符")
    actions = request.get("actions")
    _require(isinstance(actions, list) and actions and all(isinstance(a, str) and a in _ACTIONS[mode]
             for a in actions), "角色无权执行指定动作")
    _require(not meta["name"].endswith("_designer") or actions == ["test"], "测试设计师仅能设计测试")
    _require("audit" not in actions or meta["name"] == "goal_completion_auditor", "终审需要独立完成审计员")
    aliases = request.get("aliases", {})
    _require(isinstance(aliases, dict), "当前入口别名无效")
    _require(isinstance(constraints, (tuple, list)) and all(isinstance(c, dict) for c in constraints), "约束无效")
    embedded = request.get("constraints", [])
    _require(isinstance(embedded, list) and all(isinstance(c, dict) for c in embedded), "请求约束无效")
    constraints = [*constraints, *embedded]
    for rule in [request, *constraints]:
        for key in ("requires_actual", "exclusive", "preference", "require_member", "step_control"):
            _require(key not in rule or type(rule[key]) is bool, "约束标记须为布尔值")
    base = [request]
    if meta.get(host + "_model"):
        base.append({"model": meta[host + "_model"]})
    if request.get("fixed_model"):
        base.append({"model": request["fixed_model"]})
    if request.get("fixed_effort"):
        base.append({"effort": request["fixed_effort"]})
    groups, hard, soft = [], [], []
    for action in actions:
        current = [c for c in constraints if _constraint(c, request, action)]
        required = [c for c in current if not c.get("preference") or c.get("requires_actual") or c.get("exclusive")]
        suggestions = [c for c in current if c not in required]
        # Check feasibility on this entry before merging. A shared model name may be
        # unavailable, unverified or behind a bridge this request cannot use.
        single = _resolve(request, meta, host, [action], base + required, suggestions, aliases)
        _require(single, "当前单步硬条件冲突或指定配置不可用")
        if groups and request.get("step_control") is not False:
            merged = _resolve(request, meta, host, groups[-1]["actions"] + [action],
                              base + hard + required, soft + suggestions, aliases)
            if merged is not None:
                groups[-1] = merged
                hard.extend(required)
                soft.extend(suggestions)
                continue
        groups.append(single)
        hard, soft = required, suggestions
    return groups


def select(request, constraints=()):
    groups = plan(request, constraints)
    _require(len(groups) == 1, "须按动作拆分并重核预算、权限和证据")
    return groups[0]
