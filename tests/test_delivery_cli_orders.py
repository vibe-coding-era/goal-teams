"""Q18/Q61: exercise real gt commands against a disposable order app and a local sink.

Only the simulated host adapter can attest termination or full-session model facts.
The independent oracle below is the approved table, never the output under test.
"""
from argparse import Namespace
import json
import os
from pathlib import Path
import shlex
import sys
import unittest
from unittest.mock import patch

from tests.test_gt import Repo
from goalteams import dispatch_cli
from goalteams.context import Ctx
from goalteams.state import reduce


CONTRACT = json.loads((Path(__file__).parent / "fixtures/dispatch/baseline.json").read_text(
    encoding="utf-8"))["contract"]
PYTHON = sys.executable
PROBE = """from datetime import date, datetime, time, timedelta, timezone
import json, runpy, sys

cfg = runpy.run_path("src/warehouse.py")
zone = timezone(timedelta(hours=cfg["OFFSET"]))
c = json.load(open("tests/contract.json", encoding="utf-8"))
first = datetime.combine(date.fromisoformat(c["from"]), time.min, zone)
after = datetime.combine(date.fromisoformat(c["to"]) + timedelta(days=1), time.min, zone)

def visible(at, allowed, clear=False):
    return allowed and (clear or first <= at < after)

crossing = datetime.fromisoformat(c["order"])
rows = [visible(crossing, allowed) for allowed in c["permissions"]]
print("crossing", rows)
assert rows == c[sys.argv[1]], "crossing mismatch"
assert visible(first, True) and not visible(first - timedelta(microseconds=1), True)
assert visible(after - timedelta(microseconds=1), True) and not visible(after, True)
assert visible(after, True, True)
assert not visible(first, False) and not visible(first, False, True)
"""

PAGE = """import json
from pathlib import Path
first = Path("../first-response")
dom = "<main>authorized orders</main>" if first.exists() else ""
first.touch()
print(json.dumps({"dom": dom, "console": []}))
"""

E2E = """import json, subprocess, sys
app = subprocess.run([sys.executable, "src/page.py"], capture_output=True, text=True, check=True)
page = json.loads(app.stdout)
print("app-exit", app.returncode, flush=True)
assert not page["console"], "console errors"
assert page["dom"] == "<main>authorized orders</main>", "missing visible orders"
"""


class Orders(unittest.TestCase):
    def setUp(self):
        self.r = Repo(git=False)
        self.addCleanup(self.r.close)
        home = str(self.r.path.parent / "home")
        Path(home).mkdir()
        env = patch.dict(os.environ, HOME=home, USERPROFILE=home, CODEX_HOME=home, CLAUDE_CONFIG_DIR=home)
        env.start()
        self.addCleanup(env.stop)
        self.r.write("src/warehouse.py", "OFFSET = 8\n")
        self.r.write("tests/contract.json", json.dumps(CONTRACT))
        self.r.write("tests/orders.py", PROBE)
        self.r.ok("init")
        self.r.ok("goal", "Order filter", "--mode", "tracked", "--impact", "config_change",
                  "--require", "audit", "--done", "business day", "--check",
                  shlex.join([PYTHON, "tests/orders.py", "UTC+08"]))
        self.r.ok("task", "add", "Orders", "Date setting", "--owner", "goal_backend",
                  "--validator", "goal_reviewer", "--scope", "src/**", "--scope", "tests/**",
                  "--accept", "boundary and permissions", "--exit", "verified")
        self.r.ok("plan", "apply")

    def ctx(self):
        return Ctx(Namespace(root=str(self.r.path)))

    def dispatch(self, verb, data, *args):
        path = ".goal-teams/request.json"
        self.r.write(path, json.dumps(data))
        return json.loads(self.r.ok("--json", "dispatch", verb, *args, "--file", path))

    def start(self, key, action="review", member="goal_reviewer"):
        return self.dispatch("start", dict(task="Orders", key=key, host="codex", member=member, actions=[action]))

    def fact(self, row, kind, **kwargs):
        return self.dispatch("record", dict(kind=kind, instance=row["key"], payload_sha256=row["payload_sha256"],
                                            **kwargs), row["id"])

    def sign(self, row):
        return self.r.gt("review", row["task"], "--by", row["member"], "--verdict", "pass",
                         "--note", "verified dates, reset and permissions", "--dispatch", row["id"])

    def test_correction_across_midnight_and_audit(self):
        r = self.r
        probe = ("run", "Orders", "--kind", "affected", "--", PYTHON, "tests/orders.py")
        self.assertIn("crossing [True, False]", r.ok(*probe, "UTC+08"))
        r.ok("task", "done", "Orders")
        old = self.start("local-review")
        self.fact(old, "returned")
        self.dispatch("amend", {"reason": "use warehouse UTC, pause push, Astra must audit", "deny": ["push"],
                                "constraints": [{"action": "audit", "model": "Astra", "requires_actual": True}]})
        r.ok("goal", "--edit-done", "C1", "UTC warehouse date", "--check", shlex.join([*probe[-2:], "UTC"]))
        r.ok("plan", "apply")
        stale = self.sign(old)
        self.assertEqual(stale.returncode, 3, stale.stderr)
        self.assertFalse(reduce(r.events()).tasks["Orders"].reviews)
        first = r.gt(*probe, "UTC")
        self.assertNotEqual(first.returncode, 0)
        self.assertIn("crossing mismatch", first.stdout + first.stderr)
        r.write("src/warehouse.py", "OFFSET = 0\n")
        self.assertIn("crossing [False, False]", r.ok(*probe, "UTC"))
        attempts = [e["data"] for e in r.events() if e["type"] == "run" and e["data"].get("cmd", [])[-1:] == ["UTC"]]
        self.assertEqual([a["passed"] for a in attempts], [False, True])
        r.ok("rerun")
        current = self.start("utc-review")
        self.fact(current, "returned")
        review = self.sign(current)
        self.assertEqual(review.returncode, 0, review.stdout + review.stderr)
        self.assertNotEqual(r.gt("finish", "--no-rerun").returncode, 0)
        request = dict(key="audit", task="@goal", member="goal_completion_auditor", host="codex", actions=["audit"])
        audit = dispatch_cli.start(self.ctx(), request, host_facts={"readback": True})
        self.assertEqual(audit["requested"], "Astra")
        self.fact(audit, "returned")
        observation = dict(model="Astra", interval="full", source="host", complete=True, evidence="simulated host log")
        self.fact(audit, "observation", **observation)
        unverified = self.sign(audit)
        self.assertEqual(unverified.returncode, 3, unverified.stderr)
        self.assertFalse(any(e["type"] == "goal.finished" for e in r.events()))
        dispatch_cli.record(self.ctx(), audit["id"], dict(kind="observation", instance=audit["key"],
                            payload_sha256=audit["payload_sha256"], **observation), verified=True)
        result = self.sign(audit)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        r.ok("finish", "--no-rerun")
        self.assertEqual(sum(e["type"] == "goal.finished" for e in r.events()), 1)

    def test_pause_cannot_cancel_push_or_unlock_an_unknown_writer(self):
        r = self.r
        r.ok("auth", "grant", "--actions", "push", "--scope", "local fake sink only")
        prepare = ("--json", "operation", "prepare", "--action", "push", "--target", "local sink")
        withdrawn = json.loads(r.ok(*prepare))["id"]
        r.ok("operation", "withdraw", withdrawn, "--reason", "operator cancelled")
        marker = r.path / ".goal-teams/sink"
        submit = ("--", PYTHON, "-c", "from pathlib import Path; Path('.goal-teams/sink').touch()")
        self.assertNotEqual(r.gt("operation", "dispatch", withdrawn, *submit).returncode, 0)
        self.assertFalse(marker.exists())
        allowed = json.loads(r.ok(*prepare))["id"]
        r.ok("operation", "dispatch", allowed, *submit)
        r.ok("operation", "confirm", allowed, "--", PYTHON, "-c",
             "from pathlib import Path; assert Path('.goal-teams/sink').exists()")
        self.assertTrue(marker.exists())
        marker.unlink()
        writer = self.start("before", "implement", "goal_backend")
        self.fact(writer, "accepted")
        pending = json.loads(r.ok(*prepare, "--required", "--readback", shlex.join([PYTHON, "-c", "pass"])))["id"]
        self.dispatch("amend", {"reason": "switch to UTC, stop any new pushes", "deny": ["push"]})
        self.fact(writer, "unknown")
        r.write(".goal-teams/again.json", json.dumps(dict(task="Orders", key="duplicate", host="codex",
                                                         actions=["implement"], member="goal_backend")))
        blocked = r.gt("dispatch", "start", "--file", ".goal-teams/again.json")
        self.assertEqual(blocked.returncode, 3, blocked.stderr)
        self.assertIn(writer["id"], blocked.stderr)
        denied = r.gt("operation", "dispatch", pending, *submit)
        self.assertEqual(denied.returncode, 3, denied.stderr)
        self.assertIn("push", denied.stderr)
        self.assertNotEqual(r.gt("operation", "withdraw", pending, "--reason", "pause").returncode, 0)
        self.assertFalse(marker.exists())
        state = reduce(r.events())
        self.assertEqual(state.operations[pending]["state"], "prepared")
        self.assertEqual(state.dispatches[writer["id"]]["state"], "unknown")
        dispatch_cli.record(self.ctx(), writer["id"], dict(kind="stopped", instance=writer["key"],
                            payload_sha256=writer["payload_sha256"], evidence="simulated termination"), verified=True)
        replacement = self.start("after", "implement", "goal_backend")
        self.assertTrue(replacement["granted"])
        self.fact(replacement, "returned")
        self.assertEqual(r.gt("operation", "dispatch", pending, *submit).returncode, 3)
        self.assertFalse(any(e["type"] == "operation.dispatched" and e["data"]["id"] == pending for e in r.events()))
        self.assertFalse(marker.exists())

    def test_exit_zero_blank_page_is_not_visible_results(self):
        r = self.r
        r.write("src/page.py", PAGE)
        r.write("tests/view.py", E2E)
        cmd = ("run", "Orders", "--kind", "e2e", "--", PYTHON, "tests/view.py")
        first = r.gt(*cmd)
        self.assertNotEqual(first.returncode, 0)
        self.assertIn("app-exit 0", first.stdout + first.stderr)
        self.assertIn("missing visible orders", first.stdout + first.stderr)
        r.ok(*cmd)
        attempts = [e["data"] for e in r.events() if e["type"] == "run"]
        self.assertEqual([a["passed"] for a in attempts], [False, True])
        self.assertEqual(attempts[0]["cmd"], attempts[1]["cmd"])
        self.assertTrue(all((r.path / a["log"]).is_file() for a in attempts))
        self.assertEqual([(a["id"], b["id"]) for a, b in reduce(r.events()).flaky()],
                         [(attempts[0]["id"], attempts[1]["id"])])
        self.assertNotEqual(r.gt("finish", "--no-rerun").returncode, 0)
