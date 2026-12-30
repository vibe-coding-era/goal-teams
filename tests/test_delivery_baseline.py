"""Fixed public oracles. No host, network, or personal configuration required."""
import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "plugins/goal-teams/skills/goal-teams"
FIXED = json.loads((ROOT / "tests/fixtures/dispatch/baseline.json").read_text(encoding="utf-8"))


def isolated_gt(cwd, root, *args):
    if cwd.resolve() != root.resolve():
        raise ValueError("root mismatch")
    env = {k: v for k, v in os.environ.items()
           if k.upper() in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR")}
    env.update(HOME=str(cwd), USERPROFILE=str(cwd), PYTHONUTF8="1")
    return subprocess.run([sys.executable, str(SKILL / "scripts/gt.py"), "--root", str(root), *args],
                          cwd=cwd, capture_output=True, check=True, env=env)


class DeliveryBaseline(unittest.TestCase):
    def test_wrong_root_before_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp)
            child = parent / "isolated"
            child.mkdir()
            isolated_gt(parent, parent, "init")
            def snapshot():
                return {p.name: hashlib.sha256(p.read_bytes()).digest()
                        for p in (parent / ".goal-teams").iterdir() if p.is_file()}
            before = snapshot()
            with self.assertRaisesRegex(ValueError, "root mismatch"):
                isolated_gt(child, parent, "init")
            self.assertFalse((child / ".goal-teams").exists())
            isolated_gt(child, child, "init")
            self.assertTrue((child / ".goal-teams/ledger.jsonl").exists())
            self.assertEqual(snapshot(), before)

    def test_reference_contract(self):
        used = 0
        for f, bound in zip(("SKILL.md", "rules/work.md", "rules/tracked.md"), FIXED["paths"]):
            used += (SKILL / f).stat().st_size
            self.assertLessEqual(used, bound)
        c = FIXED["contract"]
        for key, hours in (("UTC+08", 8), ("UTC", 0)):
            tz = datetime.timezone(datetime.timedelta(hours=hours))
            date = datetime.datetime.fromisoformat(c["order"]).astimezone(tz).date().isoformat()
            self.assertEqual([allowed and c["from"] <= date <= c["to"]
                              for allowed in c["permissions"]], c[key])
        self.assertEqual([v == c["required"] for v in c["observed"]], c["accepted"])
        self.assertEqual(len(set(FIXED["markers"].values())), len(FIXED["markers"]))
        self.assertEqual(sum(v == "mapped" for m in FIXED["route_history"].values() for v in m.values()), 4)

    def test_economic_oracles(self):
        slow, early, switch = FIXED["economics"]
        def rate(case, arm):
            n, duration, _ = case[arm]
            return 3600 * n / duration
        self.assertAlmostEqual(rate(slow, "B") / rate(slow, "A"), .375)
        self.assertEqual(round(100 * (rate(early, "B") / rate(early, "A") - 1), 2), -21.93)
        a, b = early["penalized"]
        self.assertEqual(round(100 * (90 * a / (80 * b) - 1), 2), 41.85)
        self.assertAlmostEqual(rate(switch, "D"), 140)
        self.assertEqual(switch["D"][2] - switch["B"][2], -20)
