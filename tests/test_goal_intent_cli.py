"""The oracle is a business table. Never infer the expected command from gt."""
import contextlib
import io
import json
import os
import shlex
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.test_gt import Repo, Project
from goalteams import cli

DATA = json.loads(Path(__file__).with_name("intent_cases.json").read_text(encoding="utf-8"))
ORACLE = DATA["oracle"]


def invoke(repo, *args, codes=(0,)):
    before = Path.cwd()
    stdout, stderr = io.StringIO(), io.StringIO()
    try:
        os.chdir(repo.path)
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            status = cli.main(["--root", str(repo.path), "--json", *args])
    finally:
        os.chdir(before)
    if status not in codes:
        raise AssertionError((args, status, stdout.getvalue(), stderr.getvalue()))
    return json.loads(stdout.getvalue()) if stdout.getvalue().strip().startswith(("{", "[")) else None


def project(test):
    repo = Repo(git=False)
    test.addCleanup(repo.close)
    invoke(repo, "init")
    return repo


READABLE = [sys.executable, "verify.py", "json"]


def command(key):
    name = ORACLE[key][1]
    return [sys.executable, "verify.py", name] if name else None


def calendar(repo, reverse=False, both=False):
    data = {"month": 11 if reverse else 12, "year": 2026 if reverse or both else 2025}
    repo.write("calendar.json", json.dumps(data))
    repo.write("verify.py", """import json,sys
with open('calendar.json', encoding='utf-8') as stream:
    record = json.load(stream)
prop = sys.argv[1]
if prop != 'json':
    expected = {'month':12, 'year':2026}[prop]
    print(prop, expected, record[prop])
    sys.exit(0 if record[prop] == expected else 7)
""")


def flags(items, flag):
    return [v for key in items for v in (flag, ORACLE[key][0])] + [
        v for key in items if command(key) for v in ("--check", shlex.join(command(key)))]


class Intent(unittest.TestCase):
    def verify(self, repo, items, offset=0, **options):
        criteria = invoke(repo, "goal", "--show")["criteria"][offset:]
        expected = [{"id": "C%d" % n, "text": ORACLE[k][0], "check": command(k)}
                    for n, k in enumerate(items, offset + 1)]
        self.assertEqual(criteria, expected, "criterion command pairing differs from business intent")
        invoke(repo, "run", "A", "--kind", "affected", "--", sys.executable, "-c", "pass")
        invoke(repo, "task", "done", "A")
        finish = invoke(repo, "finish", codes=(0, 1))
        check = invoke(repo, "check", codes=(0, 1))
        report = invoke(repo, "report")["completion"]
        codes = [None if k == "H" else 0 if options.get("both") else
                 (7 if k == "M" else 0) if options.get("reverse") else ORACLE[k][2] for k in items]
        statuses = ["not_run" if v is None else "failed" if v else "passed" for v in codes]
        achieved = all(v == "passed" for v in statuses)
        for row in (finish, check, report):
            self.assertEqual([c["status"] for c in row["criteria"][offset:]], statuses)
            self.assertEqual(row["ok"], achieved)
        runs = [e["data"] for e in repo.events() if e["type"] == "run" and e["data"]["kind"] == "acceptance"]
        if offset:
            self.assertEqual((runs[0]["name"], runs[0]["cmd"], runs[0]["exit_code"]), ("C1", READABLE, 0))
        self.assertEqual([(r["name"], r["cmd"], r["exit_code"]) for r in runs[offset:]],
                         [(c["id"], c["check"], code) for c, code in zip(expected, codes) if c["check"]])
        self.assertEqual(sum(e["type"] == "goal.finished" for e in repo.events()), int(achieved))

    def test_original_table(self):
        control = project(self)
        calendar(control)
        self.assertEqual([subprocess.run(argv, cwd=control.path, capture_output=True).returncode
                          for argv in (READABLE, command("M"), command("Y"))], [0, 0, 7])
        legacy = []
        for case in DATA["cases"]:
            name, items = case["id"], case["items"]
            with self.subTest(name=name):
                repo = project(self)
                calendar(repo)
                new = name.startswith("new")
                append = name.startswith("append")
                args = ["goal", "calendar", "--impact", "config_change"]
                if new:
                    args += flags(items, "--done")
                else:
                    prefix = ["--done", "JSON 可读", "--check", shlex.join(READABLE)] if append else flags("M", "--done")
                    invoke(repo, *args, *prefix)
                    if append:
                        args = ["goal", *flags(items, "--add-done")]
                    else:
                        args = ["goal", "--edit-done", "C1", ORACLE[items][0]]
                        if name == "edit_explicit_change":
                            args += ["--check", shlex.join(command("Y"))]
                if name.endswith("blank"):
                    args[-1] = "   "
                if name.endswith("surplus"):
                    args += ["--check", shlex.join(command("Y"))]
                head = Project(repo.path).read_head()
                invoke(repo, *args, codes=(0,) if case["valid"] else (2,))
                if case["valid"]:
                    self.verify(repo, items, int(append))
                else:
                    self.assertEqual(Project(repo.path).read_head(), head)
                if case.get("scored", True) and case.get("legacy") != "inherit_month":
                    legacy.append(name)
        self.assertEqual(len(legacy), 23)

    def test_business_controls(self):
        for opts in ({"reverse": True}, {"both": True}, {}):
            with self.subTest(options=opts):
                r = project(self)
                calendar(r, **opts)
                invoke(r, "goal", "calendar", "--impact", "config_change", "--done", "JSON 可读",
                       "--check", shlex.join(READABLE))
                invoke(r, "goal", *flags("MYH", "--add-done"))
                self.verify(r, "MYH", 1, **opts)
                if opts.get("both"):
                    invoke(r, "goal", "accept", "--item", "C4", "--quote", "confirmed", "--result", "pass")
                    self.assertTrue(invoke(r, "finish")["ok"])
                    invoke(r, "finish")
                    self.assertEqual(sum(e["type"] == "goal.finished" for e in r.events()), 1)

    def test_atomic_usage_errors_and_explicit_reconfirmation(self):
        r = project(self)
        invoke(r, "goal", "calendar", *flags("M", "--done"))
        edit = ["--edit-done", "C1", "new text"]
        for args in (edit, edit + edit, edit + ["--add-done", "more"], ["--show", "--check", "x"],
                     ["--add-done", " "], ["--add-done", "item", "--check", "'"], ["--check", "true"],
                     edit + ["--check", "x", "--check", "y"], edit + ["--check", " "],
                     edit + ["--manual", "--downgrade", "--reason", "cannot discard explicit check"],
                     ["--show", "--rounds", "3"], ["--show", "--downgrade"],
                     ["--show", "--reason", "unused"], ["--add-done", "x", "--rounds", "0"],
                     ["--add-done", "item", "--done", "another"]):
            with self.subTest(args=args):
                head = Project(r.path).read_head()
                invoke(r, "goal", *args, codes=(2,))
                self.assertEqual(head, Project(r.path).read_head())
        for key in "XY":
            invoke(r, "goal", "--edit-done", "C1", ORACLE[key][0], "--check", shlex.join(command("M")))
            registered = invoke(r, "goal", "--show")["criteria"][0]["check"]
            self.assertEqual(registered == command(key), key == "X")

    def test_manual_correction_requires_authority_and_reason(self):
        r = project(self)
        invoke(r, "goal", "legacy", "--risk", "high")
        p = Project(r.path)
        p.append("goal.update", {"add_done": [{"text": ORACLE[k][0], "check": command("M")}
                                              for k in "MH"]}, "lead")
        edit = ["goal", "--edit-done", "C2", "signed", "--manual", "--downgrade"]
        auth = ["--reason", "operator verified original manual requirement"]
        head = p.read_head()
        invoke(r, *edit, codes=(2,))
        invoke(r, *edit, *auth, "--check", "true", codes=(2,))
        with patch.dict(os.environ, GT_SUBSESSION="1"):
            invoke(r, *edit, *auth, codes=(3,))
        self.assertEqual(head, p.read_head())
        invoke(r, *edit, *auth)
        g = invoke(r, "goal", "--show")
        self.assertIsNone(g["criteria"][1]["check"])
        self.assertEqual(g["risk"], "high")
        self.assertEqual(invoke(r, "check", codes=(1,))["criteria"][1]["status"], "not_run")

    def test_manual_quote_rechecked_at_commit(self):
        r = project(self)
        invoke(r, "goal", "calendar", "--done", "signed")
        original = Project.append
        def race(p, kind, *args, **kwargs):
            if kind == "goal.accept":
                original(p, "goal.update", {"bound_delivery": True,
                    "edit_done": {"id": "C1", "text": "signed", "check": None}}, "lead")
            return original(p, kind, *args, **kwargs)
        with patch.object(Project, "append", race):
            invoke(r, "goal", "accept", "--item", "C1", "--quote", "old confirmation", "--result", "pass", codes=(4,))
        self.assertFalse(any(e["type"] == "goal.accept" for e in r.events()))
