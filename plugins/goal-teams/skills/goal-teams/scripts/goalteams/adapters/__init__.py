"""Resolve only the selected adapter, after validating its entire list of extra options."""
from __future__ import annotations

from importlib import import_module

from .base import HostAdapter

ADAPTERS = {"claude": "ClaudeAdapter", "codex": "CodexAdapter", "fake": "FakeAdapter"}
SAFE_OPTIONS = {"claude": ("--no-session-persistence",), "codex": ("--color=never",), "fake": ()}


def get(name: str, extra_args=()) -> HostAdapter:
    if name not in ADAPTERS:
        raise ValueError("unknown host %r (one of %s)" % (name, ", ".join(ADAPTERS)))
    args = list(extra_args)
    if any(a not in SAFE_OPTIONS[name] for a in args) or len(set(args)) != len(args):
        raise ValueError("未经批准或重复的 --host-arg。不得覆盖会话、模型、指令或权限。")
    return getattr(import_module("." + name, __name__), ADAPTERS[name])(args)
