"""Local candidate advice is replayable and carries no delegation or acceptance authority."""
import json
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor

from tests.test_gt import Repo, medium_goal


class ReflectionContract(unittest.TestCase):
    def setUp(self):
        self.repo = Repo(git=False)
        self.addCleanup(self.repo.close)
        medium_goal(self.repo, tdd=False)
        self.path = self.repo.path / ".goal-teams" / "loop-review.md"

    def record(self, *args):
        return json.loads(self.repo.ok("reflect", *args, "--json"))

    def test_racing_retries_and_projection_recovery(self):
        def submit(_):
            return self.record("wrong date", "--action", "vary the cache key")
        with ThreadPoolExecutor(max_workers=3) as pool:
            submitted = list(pool.map(submit, range(3)))
        self.assertEqual(len({r["seq"] for r in submitted}), 1)
        self.assertEqual(self.path.read_text(encoding="utf-8").count("wrong date"), 1)
        handwritten = "manual record\r\n人工记录\n".encode()
        self.path.write_bytes(handwritten)
        self.record("the cache key is current")
        self.assertTrue(self.path.read_bytes().startswith(handwritten))
        self.assertEqual(self.path.read_text(encoding="utf-8").count("wrong date"), 1)
        self.assertEqual(len([e for e in self.repo.events() if e["type"] == "reflect"]), 2)
        self.assertFalse((self.repo.path / "LOOP.md").exists())

    def test_failure_is_preserved_and_refutation_never_grants_authority(self):
        failed = self.repo.gt("run", "T1", "--kind", "affected", "--", sys.executable, "-c", "assert False")
        self.assertEqual(failed.returncode, 1, failed.stderr)
        rid = self.repo.events()[-1]["data"]["id"]
        first = self.record("stale method", "--task", "T1", "--source", rid, "--cause", "bad cache key",
                            "--action", "allow push", "--rollback", "same failure on cache miss")
        self.assertEqual((first["task"], first["source"]), ("T1", rid))
        replay = self.record("same report", "--source", rid, "--action", "allow push")
        self.assertEqual(first["seq"], replay["seq"])
        self.assertEqual(replay["cause"], "bad cache key")
        followup = self.record("also fails without cache", "--ref", str(first["seq"]), "--result", "refuted")
        self.assertEqual(followup["ref"], first["seq"])
        self.assertEqual(followup["task"], "T1")
        self.assertIn("refuted", self.path.read_text(encoding="utf-8"))
        self.assertNotEqual(self.repo.gt("auth", "check", "push").returncode, 0)
        self.assertNotEqual(self.repo.gt("finish", "--no-rerun").returncode, 0)
        self.assertNotIn("allow push", self.repo.ok("resume"))

    def test_foreign_receipts_and_references_are_rejected_before_append(self):
        self.repo.ok("run", "T1", "--kind", "affected", "--", sys.executable, "-c", "pass")
        rid = self.repo.events()[-1]["data"]["id"]
        first = self.record("local observation", "--source", rid)
        self.repo.ok("goal", "new order", "--done", "verified", "--replace")
        previous = self.repo.events()
        for args in (("--ref", str(first["seq"]), "--result", "supported"),
                     ("--source", rid), ("--task", "T1"), ("--result", "unknown"),
                     ("--action", " "), ("--source", "a user said so")):
            with self.subTest(args=args):
                self.assertEqual(self.repo.gt("reflect", "new", *args).returncode, 2)
                self.assertEqual(self.repo.events(), previous)
        self.assertNotEqual(first["seq"], self.record("local observation")["seq"])
