"""Commit-point checks on a real temporary ledger, independent of scheduling."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.test_gt import Project
from goalteams import ledger
from goalteams.util import GTError, canonical_json

DEADLINE = "2026-10-18T08:00:02Z"


class CommitBoundary(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = p = Project(Path(tmp.name))
        ledger.init_state(p, None, None)
        p.append("init", {}, "lead")

    def test_last_instant(self):
        p = self.project
        p.append("goal", {"id": "G1"}, "lead")
        p.append("loop.lease", {"epoch": 1, "deadline_at": DEADLINE}, "lead")
        head = p.read_head()
        clock = ["2026-10-18T08:00:00Z"]
        for end in (DEADLINE, "2026-10-18T08:00:03Z"):
            with patch.object(ledger, "now_iso", side_effect=lambda: clock[0]):
                with self.assertRaisesRegex(GTError, "timed_out", msg="late finish must fail"):
                    p.append("goal.finished", {}, "lead", expect=lambda events: clock.__setitem__(0, end))
            self.assertEqual(p.read_head(), head)
            self.assertFalse(p.journal_path.exists())
        with patch.object(ledger, "now_iso", return_value="2026-10-18T08:00:01Z") as now:
            event = p.append("goal.finished", {}, "lead")
            self.assertEqual(now.call_count, 1)
            self.assertEqual(event["ts"], now.return_value)
            self.assertEqual(p.events()[-1], event)

    def test_first_protected_write_and_old_reader(self):
        p = self.project
        before = p.manifest()
        old = p.ledger_path.read_bytes()
        p.events()
        self.assertEqual(p.manifest(), before)
        with self.assertRaises(GTError):
            p.append("goal", {}, "x", expect=lambda _: self.reject())
        self.assertEqual(p.manifest(), before)
        p.append("goal", {"id": "G1"}, "lead")
        self.assertIn("bound_delivery", p.manifest()["required_capabilities"])
        self.assertEqual(p.manifest()["project"], before["project"])
        with patch.object(ledger, "READER_CAPABILITIES", frozenset()):
            with self.assertRaises(GTError):
                p.events()
            with self.assertRaises(GTError):
                p.append("reflect", {}, "x")
        self.assertTrue(p.ledger_path.read_bytes().startswith(old))

    @staticmethod
    def reject():
        raise GTError("stale")

    def test_upgrade_only_crash_and_receipt_move_failure(self):
        p = self.project
        head = p.read_head()
        original = p._atomic_json
        def interrupt(path, value):
            if path == p.journal_path:
                raise OSError("power loss")
            original(path, value)
        with patch.object(p, "_atomic_json", side_effect=interrupt), self.assertRaises(OSError):
            p.append("plan.applied", {}, "x")
        self.assertEqual(p.read_head(), head)
        self.assertIn("bound_delivery", p.manifest()["required_capabilities"])
        with self.assertRaises(GTError):
            p.append("run", {}, "x", prepare=lambda *_: ({"log": "missing"}, self.reject))
        p.append("reflect", {}, "x")
        self.assertEqual([e["type"] for e in p.events()], ["init", "run", "reflect"])
        self.assertFalse(p.journal_path.exists())
        self.assertFalse(p.verify())

    def test_old_schema_read_only_and_unknown_refusal(self):
        p = self.project
        event = p.events()[0]
        for schema in ("goal-teams/event@1", "unrecognized"):
            line = canonical_json(dict(event, schema=schema))
            p.ledger_path.write_bytes((line + "\n").encode())
            p._write_head(1, line)
            if schema.endswith("@1"):
                self.assertEqual(p.events()[0]["schema"], schema)
            else:
                with self.assertRaises(GTError):
                    p.append("reflect", {}, "x")
            self.assertEqual(p.ledger_path.read_bytes(), (line + "\n").encode())
