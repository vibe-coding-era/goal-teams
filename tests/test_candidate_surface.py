"""Source, package, release links and the two generators share one candidate."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import gen, check, make_examples, release


class Candidate(unittest.TestCase):
    def test_source_only_links(self):
        start = "<!-- goal-teams-release:start -->"
        end = "<!-- goal-teams-release:end -->"
        for name in ("README.md", "README.en.md"):
            transform = gen.version_transforms("9.91.3", "V9.91")[gen.ROOT / name]
            text = transform("用户正文\r\n" + start + "\nold\n" + end + "\r\ntail")
            self.assertIn("/releases)", text, "source version implies nonexistent release")
            self.assertNotIn("releases/tag/", text)
            self.assertIn("9.91.3", text)
            self.assertTrue(text.startswith("用户正文\r\n" + start))
            self.assertTrue(text.endswith(end + "\r\ntail"))

    def test_entry_and_upgrade(self):
        raw, display = gen.version()
        skill = (gen.SKILL / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("六步", skill)
        self.assertNotIn("gt tdd red <T>", skill)
        self.assertIn("gt init", skill)
        self.assertIn("我是 Goal Teams Lead %s。" % display, skill)
        self.assertIn("bound_delivery", (gen.ROOT / "MIGRATION.md").read_text(encoding="utf-8"))
        self.assertIn("## V" + raw + " ", (gen.ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))
        self.assertTrue(check.check_shipped_text()[0])
        self.assertTrue(check.check_generated()[0])

    def test_runtime_boundary(self):
        for f in ("tools/rsi.py", "tests/rsi_cases.json", "docs/notes.md", "develops/sample",
                  ".goal-teams/ledger.jsonl"):
            self.assertFalse(release.in_release_set(f))
        self.assertEqual(len(gen.load_members()), 20)
        self.assertFalse(list(gen.PLUGIN.rglob("rsi.py")))
        data = json.loads((gen.ROOT / "tests/acceptance.json").read_text(encoding="utf-8"))
        self.assertIn("test_candidate_surface", data.get("closed_suites", []))
        self.assertTrue(check.check_acceptance()[0])

    def test_generator_writes_utf8_lf(self):
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()):
            root = Path(folder)
            path = root / "output"
            with patch.object(gen, "ROOT", root), patch.object(gen, "planned_outputs", return_value={path: "测试\n"}), \
                    patch.object(gen, "stale_generated", return_value=[]):
                self.assertEqual(gen.main([]), 0)
            self.assertEqual(path.read_bytes(), "测试\n".encode())
            with patch.object(make_examples, "OUT", root), patch.object(make_examples, "scenario", return_value={"state.txt": "样例"}):
                self.assertEqual(make_examples.main([]), 0)
            self.assertIn("\n样例\n".encode(), (root / "state.md").read_bytes())

    def test_windows_checkout_preserves_readme_bytes(self):
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()):
            root = Path(folder)
            path = root / "README.md"
            start, end = "<!-- goal-teams-release:start -->", "<!-- goal-teams-release:end -->"
            path.write_bytes(("intro\r\n" + start + "\r\nold\r\n" + end + "\r\ntail").encode())
            with patch.object(gen, "ROOT", root), patch.object(gen, "stale_generated", return_value=[]):
                transform = gen.version_transforms("9.91.3", "V9.91")[path]
                plan = transform(path.read_text(encoding="utf-8"))
                with patch.object(gen, "planned_outputs", return_value={path: plan}):
                    self.assertEqual(gen.main([]), 0)
                    self.assertTrue(path.read_bytes().startswith(b"intro\r\n"), "README body rewritten")
                    self.assertTrue(path.read_bytes().endswith(b"\r\ntail"))
                    path.write_bytes(plan.replace("\n", "\r\n").encode())
                    self.assertEqual(gen.main(["--check"]), 0)
