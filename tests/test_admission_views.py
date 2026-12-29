import itertools
import json
import os
import unittest
from unittest.mock import patch

from tests.test_goal_intent_cli import project, invoke
from tests.test_gt import Repo, Project
from goalteams import policy


class AdmissionViews(unittest.TestCase):
    def test_paired_policy(self):
        count = 0
        for mask, risk, impact, phase, req, strict in itertools.product(
                range(1, 64), policy.RISKS, policy.IMPACTS, policy.PHASES, range(8), (False, True)):
            domains = [d for i, d in enumerate(policy.DOMAINS) if mask & (1 << i)]
            asks = [k for i, k in enumerate(("audit", "independent_review", "e2e")) if req & (1 << i)]
            direct, tracked = [policy.required_gates(m, risk, domains, impact, phase, asks,
                               {"require_independent_review": strict}) for m in ("direct", "tracked")]
            for key in set(direct) | set(tracked):
                if key not in ("plan", "scope", "criteria"):
                    self.assertEqual(direct[key], tracked[key])
            count += 1
        self.assertEqual(count, 20160)

    def test_routes(self):
        r = Repo(git=False)
        self.addCleanup(r.close)
        facts = invoke(r, "route", "--size", "discussion")
        self.assertEqual(facts["rules"], ["SKILL.md"])
        self.assertEqual(facts["mode"], "discussion")
        self.assertFalse((r.path / ".goal-teams").exists())
        for mode in ("tracked", "direct"):
            f = invoke(r, "route", "--mode", mode, "--impact", "migration")
            self.assertEqual(f["risk"], "high")
            self.assertTrue(f["gates"]["audit"]["required"])
            invoke(r, "route", "--mode", mode, "--impact", "migration", "--risk", "normal", codes=(2,))
        invoke(r, "route", "--mode", "direct", "--size", "medium", codes=(2,))

    def test_pending_view_shared_and_read_only(self):
        r = project(self)
        invoke(r, "goal", "docs", "--mode", "tracked", "--done", "approved")
        invoke(r, "task", "add", "A", "draft")
        p = Project(r.path)
        before = p.read_head()
        for frozen in (False, True):
            graph = invoke(r, "graph", "status", codes=(0, 1))
            expected = graph["readiness"]["A"]
            rows = invoke(r, "task", "list")
            packet = invoke(r, "task", "packet", "A")
            for key in ("allowed_actions", "action_reasons", "reasons"):
                self.assertEqual(rows[0][key], expected[key])
                self.assertEqual(packet[key], expected[key])
            self.assertEqual("start" in expected["allowed_actions"], frozen)
            self.assertEqual(before, p.read_head())
            if not frozen:
                self.assertIn("待冻结", (p.state / "TaskList.md").read_text(encoding="utf-8"))
                invoke(r, "task", "start", "A", codes=(3,))
                invoke(r, "task", "edit", "A", "--accept", "ready", "--add-scope", "a", "--exit", "checked")
                invoke(r, "plan", "apply")
                before = p.read_head()
        invoke(r, "task", "start", "A")

    def test_expired_memory_has_no_side_effect(self):
        r = project(self)
        invoke(r, "goal", "docs")
        p = Project(r.path)
        path = p.state / "memory.md"
        original = path.read_bytes() if path.exists() else None
        with patch.dict(os.environ, GT_SUBSESSION="1"):
            invoke(r, "memory", "add", "old entry", codes=(4,))
        self.assertEqual(path.read_bytes() if path.exists() else None, original)

    def test_default_report_names_undeclared_business(self):
        r = project(self)
        invoke(r, "goal", "docs")
        for lang, text in (("zh", "未声明业务验收"), ("en", "No business criteria")):
            report = invoke(r, "--lang", lang, "report")
            self.assertIn(text, report["body"])
            self.assertEqual(report["body"].count("## "), 3)

    def test_route_merges_flags_with_current_goal(self):
        r = project(self)
        invoke(r, "goal", "normal")
        head = Project(r.path).read_head()
        migration = invoke(r, "route", "--impact", "migration")
        self.assertEqual(migration["risk"], "high", "current goal dropped migration")
        invoke(r, "route", "--impact", "migration", "--risk", "normal", codes=(2,))
        release = invoke(r, "route", "--release", "--agent")
        self.assertIn("agent", release["domains"])
        self.assertEqual(release["phase"], "release")
        self.assertEqual(head, Project(r.path).read_head())

    def test_auto_freeze_and_stale_resume(self):
        r = project(self)
        invoke(r, "goal", "docs", "--impact", "docs_only")
        r.write("doc.md", "one")
        invoke(r, "task", "add", "A", "draft", "--kind", "doc", "--scope", "doc.md", "--accept", "published")
        p = Project(r.path)
        with self.subTest(stage="draft"):
            self.assertIn("待冻结", (p.state / "TaskList.md").read_text(encoding="utf-8"),
                          "unfrozen task marked ready")
            self.assertTrue(invoke(r, "task", "packet", "A")["auto_freeze"])
        invoke(r, "task", "done", "A")
        invoke(r, "review", "A", "--by", "goal_reviewer", "--verdict", "pass")
        self.assertNotIn("start", invoke(r, "task", "list")[0]["allowed_actions"])
        r.write("doc.md", "two")
        resume = invoke(r, "resume")
        self.assertNotIn("A draft", str(resume["sections"]["已解决问题"]))
        self.assertIn("过期", str(resume["sections"]["未决事项"]))


class EntryAndReports(unittest.TestCase):
    def test_installable_cli(self):
        from tests.test_gt import SCRIPTS
        self.assertLessEqual((SCRIPTS / "goalteams/cli.py").stat().st_size, 65536, "CLI exceeds package limit")

    def test_tracked_route_starts_with_init(self):
        repo = Repo(git=False)
        self.addCleanup(repo.close)
        self.assertRegex(repo.ok("route", "--mode", "tracked"), r"gt init.*gt goal")

    def test_both_reports_after_finish_and_goal_change(self):
        repo = project(self)
        repo.ok("goal", "configuration", "--impact", "config_change")
        import sys
        repo.ok("run", "A", "--kind", "affected", "--", sys.executable, "-c", "pass")
        repo.ok("task", "done", "A")
        repo.ok("finish")
        repo.ok("reflect", "risk", "--action", "draft-317")
        for fmt in ("brief", "six"):
            self.assertIn("draft-317", repo.ok("report", "--format", fmt))
        repo.ok("goal", "next")
        self.assertNotIn("draft-317", repo.ok("report", "--format", "six"))
