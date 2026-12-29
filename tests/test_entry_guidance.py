"""Run published starting instructions in empty projects, without host or model calls."""
import json
import re
import shlex
import sys
import unittest

from tests.test_gt import Repo, SCRIPTS

SKILL = SCRIPTS.parent
EVALS = SKILL.parents[1] / "evals"


def read(path):
    return path.read_text(encoding="utf-8")


class EmptyProject(Repo):
    def gt(self, *args, **kwargs):
        # A temporary directory inside another project must never inherit its ledger.
        return super().gt("--root", str(self.path), *args,
                          env={"GIT_CEILING_DIRECTORIES": str(self.path.parent.resolve())}, **kwargs)


class EntryGuidance(unittest.TestCase):
    def empty(self):
        repo = EmptyProject(git=False)
        self.addCleanup(repo.close)
        repo.path = repo.path / "empty"
        repo.path.mkdir()
        return repo

    def test_routes_and_planning(self):
        host = read(SKILL / "agents/openai.yaml")
        card = read(SKILL / "templates/requirement-card.md")
        for doc in [host, card, read(SKILL / "templates/test-plan.md"),
                    read(SKILL / "rules/work.md"), read(SKILL / "rules/tracked.md")]:
            self.assertNotRegex(doc, r"(?i)\b(small|medium|large)\b|--size|按规模|文件数",
                                "obsolete size routing in starting instructions")
        for text in (host, card):
            self.assertRegex(text, r"只规划[^。\n]*不建")
            self.assertIn("不改代码", text)
        repo = self.empty()
        for mode, expected in (("discussion", []), ("direct", ["rules/work.md"]),
                               ("tracked", ["rules/work.md", "rules/tracked.md"])):
            self.assertIn(mode, host)
            option = "--size" if mode == "discussion" else "--mode"
            facts = json.loads(repo.ok("--json", "route", option, mode))
            self.assertEqual(facts["rules"], ["SKILL.md"] + expected)
            self.assertFalse(list(repo.path.iterdir()))

    def test_first_commands(self):
        work = read(SKILL / "rules/work.md")
        tracked = read(SKILL / "rules/tracked.md")
        self.assertIn("gt tdd red", work)
        self.assertIn("gt plan apply", tracked)
        for text, mode, impact, marker in (
                (work, "direct", "config_change", "--impact config_change"),
                (work, "direct", "docs_only", "--impact docs_only"),
                (tracked, "tracked", "behavior_change", "--mode tracked")):
            with self.subTest(marker=marker):
                commands = re.findall(r"`(gt [^`\n]+)`", text)
                examples = [c for c in commands if c.startswith("gt goal ") and marker in c]
                self.assertEqual(len(examples), 1, marker)
                self.assertLess(commands.index("gt init"), commands.index(examples[0]))
                repo = self.empty()
                repo.ok("init")
                repo.ok(*shlex.split(examples[0])[1:])
                goal = json.loads(repo.ok("--json", "goal", "--show"))
                self.assertEqual((goal["mode"], goal["impact"]), (mode, impact))
                if mode == "tracked":
                    self.assertTrue(goal["criteria"][0]["check"])
                else:
                    self.assertFalse(goal["gates"]["tdd"]["required"])
                    self.assertEqual(goal["gates"]["affected"]["required"], impact == "config_change")

    def test_limits_and_sources(self):
        from tools import check
        for verify in (check.check_route_table, check.check_budgets, check.check_generated):
            passed, details = verify()
            self.assertTrue(passed, details)
        direct = sum(len((SKILL / path).read_bytes()) for path in ("SKILL.md", "rules/work.md"))
        self.assertLess(direct, 8069)
        self.assertLessEqual(direct + len((SKILL / "rules/tracked.md").read_bytes()), 14336)

    def test_evidence_and_evaluation_boundaries(self):
        work = read(SKILL / "rules/work.md")
        for term in ("red_verified", "gt tdd green", "--self", "correlated_reviewer",
                     "gt auth grant", "gt auth check", "gt finish", "gt goal accept"):
            self.assertIn(term, work)
        self.assertNotIn("gt tdd green", read(SKILL / "templates/test-plan.md"))
        acceptance = read(SKILL / "templates/acceptance.md")
        self.assertNotIn("gt check` 退出码 0", acceptance)
        self.assertIn("self_reported", acceptance)
        agent = read(SKILL / "rules/agent-dev.md")
        for term in ("--name baseline", "--name agent", "计分", "保护项"):
            self.assertIn(term, agent)
        self.assertNotIn("正数说明 skill 有帮助", read(EVALS / "README.md"))
        comparison = read(EVALS / "comparison.md")
        for term in ("study_status", "candidate_decision", "review_eligible", "reject",
                     "hold", "批准", "实际加载", "撤回"):
            self.assertIn(term, comparison)

    def test_reflection_and_project_decisions(self):
        repo = self.empty()
        repo.ok("init")
        repo.ok("goal", "check configuration", "--mode", "direct", "--impact", "config_change")
        repo.write("settings.json", '{"active": false}')
        repo.ok("run", "A", "--kind", "affected", "--", sys.executable, "-c",
                "import json; assert json.load(open('settings.json'))['active'] is False")
        repo.ok("task", "done", "A")
        repo.ok("finish")
        actions = ["--action", "draft-317", "--action", "second", "--action", "third"]
        before = repo.events()
        self.assertEqual(repo.gt("reflect", "risk", *actions, "--action", "fourth").returncode, 2)
        self.assertEqual(repo.events(), before)
        repo.ok("reflect", "risk", *actions)
        self.assertIn("draft-317", repo.ok("report"))
        self.assertNotIn("draft-317", repo.ok("resume"))
        repo.ok("goal", "next")
        repo.ok("task", "add", "B", "next task")
        self.assertNotIn("draft-317", repo.ok("report"))
        self.assertNotIn("draft-317", repo.ok("task", "packet", "B"))
        repo.write("policy.md", "approved-practice")
        repo.ok("memory", "add", "approved policy.md@r8 for B", "--section", "决策")
        repo.ok("context", "add", "rule", "r8", "--link", "policy.md")
        self.assertIn("approved policy.md@r8 for B", repo.ok("resume"))
        repo.write("policy.md", "restored-practice")
        repo.ok("memory", "add", "withdraw r8 restore policy.md@r7", "--section", "决策")
        resume = repo.ok("resume")
        self.assertLess(resume.index("approved policy.md@r8"), resume.index("withdraw r8"))
        self.assertIn("资料", resume)
        packet = repo.ok("task", "packet", "B")
        for stale in ("draft-317", "approved-practice", "policy.md@r8"):
            self.assertNotIn(stale, packet)
        tracked = read(SKILL / "rules/tracked.md")
        for term in ("gt reflect", "候选", "批准", "版本", "撤回", "加载", "gt context add"):
            self.assertIn(term, tracked)
