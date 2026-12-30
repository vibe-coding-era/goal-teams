"""Role selection is planning, never authority or proof of a model run."""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tests.test_gt import ROOT, SCRIPTS
from tools import gen
from goalteams import pm, selection
from goalteams.util import GTError


def req(**kwargs):
    return dict({"task": "F1.api", "member": "goal_backend", "host": "codex",
                 "actions": ["red", "implement", "green"]}, **kwargs)


class SingleSource(unittest.TestCase):
    def test_bad_inputs_and_legacy_migration_before_emission(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(gen, "MEMBERS", Path(folder)):
            base = ROOT / "members"
            for f in ("_protocol.md", "_readonly.md", "goal_backend.md", "goal_docs.md"):
                shutil.copy(base / f, folder)
            path = Path(folder) / "goal_backend.md"
            original = path.read_text(encoding="utf-8")
            for src in (original.replace("goal_backend", "goal_docs"),
                        original.replace("后端工程师", "文档工程师"),
                        original.replace("general", "not_a_skill"),
                        original.replace("mode: write", "mode: admin"),
                        original.replace("mode: write", "mode: write\nmodel: shared")):
                path.write_text(src, encoding="utf-8")
                with self.assertRaises(gen.GenError):
                    gen.planned_outputs()
            path.write_text(original.replace("mode: write", "mode: write\nmodel: one\nmodel_host: claude"),
                            encoding="utf-8")
            role = next(m for m in gen.load_members() if m["name"] == "goal_backend")
            self.assertIn('model: "one"', gen.claude_agent(role))
            self.assertNotIn('model = "one"', gen.codex_agent(role))

    def test_config_source_and_effort(self):
        member = gen.load_members()[0]
        self.assertEqual(member["effort_source"], "default")
        self.assertIn('model_reasoning_effort = "low"', gen.codex_agent(dict(member, effort="low")))
        for value in ("inherit", "per_call"):
            self.assertNotIn("model_reasoning_effort", gen.codex_agent(dict(member, effort=value)))
        self.assertEqual(gen.planned_outputs(), gen.planned_outputs())

    def test_both_installations_select_exactly_one_intact_role(self):
        with tempfile.TemporaryDirectory() as folder:
            for host in ("claude", "codex"):
                home = Path(folder) / host
                env = dict(os.environ, HOME=folder, USERPROFILE=folder, CODEX_HOME=str(home),
                           CLAUDE_CONFIG_DIR=str(home), XDG_CONFIG_HOME=str(home / ".config"),
                           PYTHONDONTWRITEBYTECODE="1")
                subprocess.run([sys.executable, str(ROOT / "tools/install.py"), "--host", host,
                                "--home", str(home), "--skills-dir", str(home / "skills")],
                               cwd=folder, env=env, check=True, capture_output=True)
                profiles = home / "skills/goal-teams/scripts/goalteams/profiles"
                self.assertFalse((home / "members").exists())
                with patch.object(selection, "_PROFILES", profiles):
                    for role in gen.load_members():
                        name = role["name"]
                        meta = selection.profile(name)
                        with patch.object(selection, "_read", wraps=selection._read) as read:
                            self.assertEqual(selection.protocol(name, meta["protocol_sha256"]), "")
                            self.assertEqual([c.args for c in read.call_args_list], [(name, ".json")])
                            read.reset_mock()
                            self.assertEqual(selection.protocol(name, mode=role["mode"]), role["body"])
                            self.assertEqual([c.args for c in read.call_args_list], [(name, ".json"), (name, ".md")])
                    path = profiles / "goal_backend.md"
                    path.write_text("unselected material", encoding="utf-8")
                    with self.assertRaises(GTError):
                        selection.protocol("goal_backend", mode="write")
                    path.unlink()
                    with self.assertRaises(GTError):
                        selection.protocol("goal_backend", mode="write")
                    self.assertIn("## 成员协议", selection.protocol("goal_qa", mode="runner"))

    def test_no_fallback_to_source_or_weaker_policy(self):
        for member, mode, digest in (("goal_backend", "runner", None), ("goal_backend", None, None),
                                     ("goal_backend", "write", "stale"), ("goal_missing", "write", None),
                                     ("../../members/goal_backend", "write", None)):
            with self.assertRaises(GTError):
                selection.protocol(member, digest, mode)

    def test_default_paths_import_no_selection_payload(self):
        command = ("import sys;sys.path.insert(0,sys.argv[1]);from goalteams import routes;"
                   "assert routes.discussion()['rules']==['SKILL.md'];"
                   "assert routes.describe('direct')['team']==[];"
                   "assert not any('selection' in p or p.endswith('.pm') for p in sys.modules)")
        subprocess.run([sys.executable, "-c", command, str(SCRIPTS)], check=True)


class RouteSelection(unittest.TestCase):
    def test_host_evidence_and_glm(self):
        for host in ("codex", "claude", "cursor", "kimi-code", "qwen-code", "qoder", "trae"):
            options = req(host=host, entry="cli", version="x", verified=True)
            if host == "trae":
                with self.assertRaises(GTError):
                    selection.select(options)
                options["probes"] = dict.fromkeys(("skill", "location", "instructions", "manual", "sandbox"), True)
            result = selection.select(options)
            self.assertEqual((result["host"], result["requested"]), (host, "inherit"))
        for invalid in (req(host="glm"), req(host="~/.agents"), req(host="qoder"),
                        req(host_facts=["claude", "codex"]), req(target_host="claude")):
            with self.assertRaises(GTError):
                selection.select(invalid)
        glm = selection.select(req(host="claude", provider="glm", entry="plugin"))
        self.assertEqual((glm["registration"], glm["provider"]), ("goal-teams:goal_backend", "glm"))
        self.assertEqual(selection.select(req(host="claude"))["registration"], "goal_backend")

    def test_six_historical_pairs_do_not_enable_live_models(self):
        historical = {"codex": {"flash": "mapped", "pro": "blocked", "k3": "bridge"},
                      "claude": {"flash": "mapped", "pro": "mapped", "k3": "mapped"}}
        for host, paths in historical.items():
            for model, route in paths.items():
                request = req(host=host, model=model, catalog={model: {"route": route}})
                with self.assertRaises(GTError):
                    selection.select(request)
                # Only a separate, current, verified native route can authorize that selection.
                request["catalog"][model] = {"route": "native" if route == "mapped" else route, "verified": True}
                if route == "mapped":
                    self.assertEqual(selection.select(request)["requested"], model)
                else:
                    with self.assertRaises(GTError):
                        selection.select(request)
        bridge = req(model="k3", catalog={"k3": {"verified": True, "route": "bridge"}}, bridge_authorized=True)
        self.assertEqual(selection.select(bridge)["route"], "bridge")

    def test_exact_model_and_permission(self):
        for invalid in (req(model="pro", fixed_model="flash"), req(model="x", aliases={"x": ["wrong", "dup"]}),
                        req(effort="high", fixed_effort="low"), req(authorized=False), req(observed="x"),
                        req(mode="runner"), req(actions=["spawn"]), req(actions=["change_budget"]),
                        req(member="goal_reviewer", actions=["run"]), req(member="goal_qa", actions=["done"]),
                        req(member="goal_unit_test_designer", actions=["implement"]),
                        req(member="goal_reviewer", actions=["audit"])):
            with self.assertRaises(GTError):
                selection.select(invalid)
        self.assertEqual(selection.select(req(member="goal_unit_test_designer", actions=["test"]))["mode"], "write")
        self.assertEqual(selection.select(req(member="goal_reviewer", actions=["review"]))["mode"], "read-only")
        self.assertEqual(selection.select(req(member="goal_qa", actions=["green"]))["mode"], "runner")
        named = req(model="alias", aliases={"alias": "valid"})
        self.assertEqual(selection.select(named)["canonical"], "valid")
        with self.assertRaises(GTError):
            selection.select(req(), [{"member": "@frontend", "require_member": True}])

    def test_actual_and_exclusive(self):
        for bad in (req(model="a", requires_actual=True), req(readback=True, requires_actual=True),
                    req(model="a", exclusive=True, isolated=True), req(cross_domain=True, clean_context=True)):
            with self.assertRaises(GTError):
                selection.select(bad)
        good = req(model="a", exclusive=True, clean_context=True, restricted_access=True, sanitized=True, readback=True)
        self.assertTrue(selection.select(good)["exclusive"])
        for field in ("clean_context", "restricted_access", "sanitized", "readback"):
            with self.assertRaises(GTError):
                selection.select(dict(good, **{field: False}))

    def test_group_intersection_not_greedy_preference(self):
        common = [{"action": "red", "models": ["x", "y"]}, {"action": "green", "model": "y"}]
        self.assertEqual(selection.select(req(), common)["requested"], "y")
        hard = [dict(action=step, model=m) for step, m in zip(req()["actions"], "xyx")]
        self.assertEqual([item["requested"] for item in selection.plan(req(), hard)], list("xyx"))
        with self.assertRaises(GTError):
            selection.select(req(), hard)
        soft = [dict(row, preference=True) for row in hard]
        self.assertEqual(selection.select(req(), soft)["requested"], "inherit")
        self.assertEqual(len(selection.plan(req(step_control=False))), 3)
        with self.assertRaises(GTError):
            selection.select(req(), [hard[0], dict(hard[0], model="z")])

    def test_preference_priority_and_fallback(self):
        config = req(catalog={v: {"verified": True} for v in "abcd"})
        choices = [dict(preference=True, model="a"), dict(preference=True, model="b", action="red"),
                   dict(preference=True, model="c", member="@backend"),
                   dict(preference=True, model="d", task="F1.api")]
        for _ in range(4):
            self.assertEqual(selection.select(config, choices)["requested"], choices.pop()["model"])
        self.assertEqual(selection.select(config, [dict(model="x", preference=True)])["requested"], "inherit")
        x = selection.select(config, [dict(model="x", models=["c", "d"])])
        self.assertEqual(x["requested"], "c")
        self.assertEqual(selection.select(config, [dict(model="x", member="@frontend")])["requested"], "inherit")

    def test_untrusted_input_and_role_aliases(self):
        for source in ("log", "attachment", "code", "screen", "member"):
            self.assertEqual(selection.targets("@lead", source), ())
            self.assertEqual(selection.select(req(), [dict(source=source, model="x")])["requested"], "inherit")
        self.assertEqual(selection.targets("@lead"), ("lead",))
        self.assertEqual(selection.targets("@review"), ("goal_reviewer",))
        self.assertEqual(set(selection.targets("@test-runner")),
                         {"goal_unit_test_runner", "goal_api_integration_test_runner", "goal_e2e_test_runner"})

    def test_shadow_does_not_change_parameters(self):
        sample = req()
        original = copy.deepcopy(sample)
        a = selection.select(sample)
        b = selection.select(req(critical=True))
        c = selection.select(req(member="goal_e2e_test_runner", actions=["run"], fixed_assertion=True))
        d = selection.select(req(member="goal_e2e_test_runner", actions=["run"], visual=True, vision=True))
        self.assertEqual(sample, original)
        self.assertEqual([v["recommended"] for v in (a, b, c, d)], ["general", "deep", "light", "vision"])
        self.assertEqual({v["requested"] for v in (a, b, c, d)}, {"inherit"})
        self.assertEqual(selection.select(req(persistent=True)), a)


class PMViews(unittest.TestCase):
    def test_summary_preserves_denominator(self):
        rows = [dict(id="M1", delivery_kind="template", status="accepted", consumers=[
                    dict(task="F1.ui", accepted=True), dict(task="F2.ui", accepted=False)]),
                dict(id="F1", delivery_kind="feature", status="accepted"),
                dict(id="F2", delivery_kind="feature", status="stale")]
        self.assertEqual(pm.progress(rows)["text"], "**PM** 更新　功能 1/2 通过，模板 1/1 可用，实际采用 1/2。")
        rows.append(dict(id="F3", delivery_kind="feature", status="cancelled"))
        summary = pm.progress(rows)
        self.assertEqual(summary["feature"], {"accepted": 1, "total": 3})
        self.assertEqual([i["id"] for i in summary["open"]], ["F3", "F2"])
        self.assertEqual(pm.progress([{"id": "old"}])["text"], "")

    def test_pm_lifecycle_and_assignment(self):
        backend = dict(member="goal_backend", id="D14", task="F1", status="submitted", requested="Sol", seq=3)
        self.assertIn("计划安排", pm.announcement(dict(backend, status="planned")))
        self.assertIn("正在安排成员 **后端工程师**", pm.announcement(backend))
        self.assertIn("运行型号待确认", pm.announcement(backend))
        self.assertIn("拒绝受理", pm.announcement(dict(backend, status="rejected")))
        self.assertIn("等待验证", pm.announcement(dict(backend, status="returned")))
        self.assertIn("自评", pm.announcement(dict(backend, self_review=True)))
        self.assertIn("不作独审", pm.announcement(dict(backend, temporary=True)))
        self.assertIn("Agent 产品经理", pm.announcement(dict(backend, member="goal_agent_product_manager")))
        self.assertIn("**产品经理**", pm.announcement(dict(backend, member="goal_product")))
        self.assertEqual(pm.brief([dict(backend, observed="Sol", readback_only=True)]), "")
        changed = dict(backend, observed="Astra", seq=5)
        lines = pm.brief([changed, dict(backend, id="D15"), backend]).splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("请求 **Sol**，实际为 **Astra**", lines[0])
        self.assertIn("D15", lines[1])

    def test_manual_handoff_no_transport_and_no_assumed_cancel(self):
        data = dict(id="S1", workspace="project-a", screen="filter", goal="按营业日筛选", correction="按 UTC",
                    boundary="禁止推送", deadline="30 min", pending="复验", accept="边界正确",
                    raw_prompt="must not be exported", foreground_paused=True, cancel_requested=True)
        one = pm.handoff(data)
        self.assertFalse(one["sent"] or one["backend_stopped"])
        self.assertEqual(one["external_result"], "unknown")
        self.assertNotIn("raw_prompt", one["summary"])
        seen = {data["id"]: one["digest"]}
        self.assertTrue(pm.handoff(data, seen)["duplicate"])
        for altered in (dict(data, goal="wrong"), dict(data, workspace="private/path"),
                        dict(data, goal="password=hidden")):
            with self.assertRaises(GTError):
                pm.handoff(altered, seen)


if __name__ == "__main__":
    unittest.main()
