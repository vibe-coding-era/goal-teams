"""Consecutive user changes, PM display, and byte accounting across the real CLI."""
import json
import unittest

from tests.test_gt import Repo, medium_goal
from tests.test_v295_graph_contract import sample
from goalteams import dispatch, graph_contract, render
from goalteams.state import reduce
from goalteams.util import GTError


class Corrections(unittest.TestCase):
    def setUp(self):
        self.r = Repo(git=False)
        self.addCleanup(self.r.close)
        medium_goal(self.r, tdd=False)
        self.r.ok("plan", "apply")

    def call(self, verb, data, *extra):
        self.r.write(".goal-teams/item.json", json.dumps(data))
        return self.r.ok("dispatch", verb, *extra, "--file", ".goal-teams/item.json")

    def test_new_prohibition_preserves_old_bans_and_model_obligations(self):
        self.call("amend", dict(reason="no push", deny=["push"], constraints=[
            dict(actions=["implement", "affected"], member="goal_backend", require_member=True)]))
        self.call("amend", dict(reason="pause release", deny=["release"], constraints=[
            dict(action="review", member="goal_reviewer", require_member=True)]))
        s = reduce(self.r.events())
        self.assertTrue(dispatch.denied(s, "push"))
        self.assertTrue(dispatch.denied(s, "release"))
        self.assertEqual(len(dispatch.work_problems(s, "T1")), 2)
        self.call("amend", dict(reason="withdraw only one", lift_deny=["release"], clear_actions=["affected"]))
        s = reduce(self.r.events())
        self.assertTrue(dispatch.denied(s, "push"))
        self.assertFalse(dispatch.denied(s, "release"))
        self.assertEqual(len(dispatch.work_problems(s, "T1")), 1)
        self.assertIn("implement", dispatch.work_problems(s, "T1")[0])
        self.assertTrue(any("审核" in msg for msg in dispatch.problems(s)))

    def test_real_updates_distinguish_submission_return_and_duplicate(self):
        row = json.loads(self.call("start", dict(task="T1", member="goal_backend", key="solo",
                                                actions=["implement"], host="codex"), "--json"))
        from argparse import Namespace
        from goalteams import dispatch_cli
        from goalteams.context import Ctx
        messages = []
        ctx = Ctx(Namespace(root=str(self.r.path)))
        dispatch_cli.submit(ctx, row, lambda metadata, body: messages.append(metadata.get("announcement", "")))
        self.assertIn("**PM** 正在安排成员 **后端工程师**", messages[0])
        fact = dict(kind="accepted", instance="worker", payload_sha256=row["payload_sha256"])
        self.assertIn("已接收", self.call("record", fact, row["id"]))
        self.assertEqual(self.call("record", fact, row["id"]).strip(), "")
        self.assertIn("等待验证", self.call("record", dict(fact, kind="returned"), row["id"]))
        self.assertIn("等待验证", self.r.ok("dispatch", "status"))
        self.assertEqual(json.loads(self.r.ok("dispatch", "status", "--json"))["used"], 1)

    def test_pm_is_lead_not_a_human_or_independent_auditor(self):
        self.assertNotEqual(self.r.gt("review", "@goal", "--by", "PM", "--verdict", "pass",
                                      "--note", "self").returncode, 0)
        self.r.ok("review", "@goal", "--by", "PM", "--self", "--verdict", "pass", "--note", "own review")
        event = self.r.events()[-1]["data"]
        self.assertEqual((event["by"], event["assurance"]), ("lead", "self"))

    def test_weak_model_preference_does_not_relax_required_member(self):
        self.call("amend", dict(reason="named", constraints=[
            dict(action="review", member="goal_reviewer", model="X", require_member=True, preference=True)]))
        state = reduce(self.r.events())
        self.assertTrue(dispatch.problems(state, "T1"))
        from goalteams.resume_packet import _restricted
        self.assertTrue(_restricted(state.dispatch_constraints["@goal"], "codex"))

    def test_config_conflict_is_not_hidden_by_incomplete_or_combined_facts(self):
        row = dict(requested="X", canonical="X", provider="P", effort="high", state="running",
                   instance="unit", payload_sha256="first", facts=[])
        fact = dict(verified=True, payload_sha256="first", instance="unit", kind="observation",
                    evidence="real record", source="host", interval="full",
                    complete=True, model="X", provider="P", effort="high")
        row = dispatch._facts(row, [fact])
        self.assertTrue(row["verified_model"])
        for observation in (dict(interval="partial", complete=False, model=None, provider="Q"),
                            dict(kind="returned", model="Y"), dict(kind="returned", effort="low")):
            with self.subTest(change=observation):
                altered = dispatch._facts(row, [dict(fact, **observation)])
                self.assertTrue(altered.get("disputed"))
                self.assertFalse(altered.get("verified_model"))

    def test_unassigned_role_does_not_force_matching_dispatch(self):
        self.call("amend", dict(task="T1", reason="conditional", constraints=[
            dict(action="implement", member="goal_frontend", model="X")]))
        self.assertEqual(dispatch.work_problems(reduce(self.r.events()), "T1"), [])

    def test_plain_return_is_not_a_proof_of_model_submission(self):
        self.call("amend", dict(task="T1", reason="assigned", constraints=[
            dict(action="implement", member="goal_backend", require_member=True, model="X")]))
        row = json.loads(self.call("start", dict(task="T1", member="goal_backend", key="solo",
                                                actions=["implement"], host="codex"), "--json"))
        self.call("record", dict(kind="returned", instance="worker", payload_sha256=row["payload_sha256"]),
                  row["id"])
        self.assertTrue(dispatch.work_problems(reduce(self.r.events()), "T1"))

        status = self.r.ok("status")
        self.assertNotIn("缺口 0", status)
        self.assertIn(row["id"], status)
        self.assertIn("提交凭证", status)

    def test_proven_request_does_not_require_an_optional_readback(self):
        from argparse import Namespace
        from goalteams import dispatch_cli
        from goalteams.context import Ctx
        self.call("amend", dict(task="T1", reason="assigned", constraints=[
            dict(action="implement", member="goal_backend", require_member=True, model="X")]))
        row = json.loads(self.call("start", dict(task="T1", member="goal_backend", key="solo",
                                                actions=["implement"], host="codex"), "--json"))
        dispatch_cli.submit(Ctx(Namespace(root=str(self.r.path))), row, lambda *_: None)
        self.call("record", dict(kind="returned", instance="worker", payload_sha256=row["payload_sha256"]),
                  row["id"])
        self.assertEqual(dispatch.work_problems(reduce(self.r.events()), "T1"), [])

        self.assertEqual(json.loads(self.r.ok("status", "--json"))["dispatch"]["problems"], [])

    def test_dispatch_and_run_bans_cover_all_entry_points(self):
        import sys
        self.call("amend", dict(task="T1", reason="pause", deny=["dispatch", "run"]))
        with self.assertRaises(AssertionError):
            self.call("start", dict(task="T1", member="goal_backend", key="stop",
                                    actions=["implement"], host="codex"))
        self.assertNotEqual(self.r.gt("run", "T1", "--kind", "affected", "--", sys.executable,
                                      "-c", "pass").returncode, 0)
        self.assertFalse(any(e["type"] == "run.started" for e in self.r.events()))

    def test_mandatory_role_needs_an_explicit_step_and_identity(self):
        for rule in [dict(require_member=True, member="goal_backend"),
                     dict(require_member=True, action="implement")]:
            with self.subTest(rule=rule), self.assertRaises(AssertionError):
                self.call("amend", dict(reason="incomplete", constraints=[rule]))

    def test_restart_status_includes_unsettled_delegation_and_unknown_cost(self):
        import sys
        command = ["run", "T1", "--kind", "affected", "--", sys.executable, "-c",
                   "from pathlib import Path;p=Path('.goal-teams/once');ok=p.exists();p.touch();exit(int(not ok))"]
        self.assertNotEqual(self.r.gt(*command).returncode, 0)
        self.r.ok(*command)
        self.r.ok("task", "done", "T1")
        job = dict(task="T1", member="goal_reviewer", host="codex")
        check = json.loads(self.call("start", dict(job, key="check", actions=["review"]), "--json"))
        self.call("record", dict(kind="returned", instance="a", payload_sha256=check["payload_sha256"]), check["id"])
        work = json.loads(self.call("start", dict(job, key="work", actions=["investigate"]), "--json"))
        before = self.r.events()
        info = json.loads(self.r.ok("status", "--json"))["dispatch"]
        self.assertEqual(info["in_flight"], [work["id"]])
        self.assertEqual(info["awaiting_review"], [check["id"]])
        self.assertIsNone(info["cost"])
        self.assertEqual(len(info["unstable"]), 1)
        status = self.r.ok("status")
        self.assertNotIn("缺口 0", status)
        self.assertIn("cost unknown", self.r.ok("status", "--lang", "en"))
        self.assertEqual(self.r.events(), before)
        for text in (status, self.r.ok("resume"), self.r.ok("report")):
            for part in (work["id"], check["id"], "费用未知", "不稳定"):
                self.assertIn(part, text)
        self.assertNotEqual(self.r.gt("finish", "--no-rerun").returncode, 0)

    def managed(self, **rule):
        from argparse import Namespace
        from goalteams.context import Ctx
        self.call("amend", dict(task="T1", reason="assigned", constraints=[
            dict(action="implement", member="goal_backend", require_member=True, **rule)]))
        row = json.loads(self.call("start", dict(task="T1", member="goal_backend", key="solo",
                                                actions=["implement"], host="codex"), "--json"))
        return Ctx(Namespace(root=str(self.r.path))), row

    def test_revoked_during_announcement_never_sends(self):
        from unittest.mock import patch
        from goalteams import dispatch_cli
        ctx, row = self.managed(model="X")
        def revoke(*_):
            dispatch_cli.amend(ctx, dict(reason="no longer wanted", deny=["dispatch"]))
            return "revoked"
        sent = []
        with patch.object(dispatch_cli, "_brief", revoke), self.assertRaises(GTError):
            dispatch_cli.submit(ctx, row, lambda *_: sent.append(1))
        self.assertEqual(sent, [])

    def test_failed_transport_is_not_a_submission_receipt(self):
        from goalteams import dispatch_cli
        ctx, row = self.managed(model="X")
        def failed(*_):
            raise RuntimeError("connection dropped")
        with self.assertRaises(RuntimeError):
            dispatch_cli.submit(ctx, row, failed)
        with self.assertRaises(GTError):
            dispatch_cli.submit(ctx, row, lambda *_: self.fail("sent twice"))
        self.call("record", dict(kind="returned", instance="worker", payload_sha256=row["payload_sha256"]),
                  row["id"])
        self.assertTrue(dispatch.work_problems(reduce(self.r.events()), "T1"))

    def test_effort_needs_trusted_submission_too(self):
        ctx, row = self.managed(effort="high")
        self.call("record", dict(kind="returned", instance="worker", payload_sha256=row["payload_sha256"]),
                  row["id"])
        self.assertTrue(dispatch.work_problems(reduce(self.r.events()), "T1"))

    def test_lead_alias_is_not_an_independent_signer(self):
        self.assertNotEqual(self.r.gt("review", "@goal", "--by", "@lead", "--verdict", "pass",
                                      "--note", "self").returncode, 0)

    def test_refused_submission_did_not_participate(self):
        from goalteams import dispatch_cli
        ctx, row = self.managed(model="X")
        dispatch_cli.submit(ctx, row, lambda *_: None)
        text = self.call("record", dict(kind="rejected", payload_sha256=row["payload_sha256"]), row["id"])
        self.assertIn("拒绝受理，未参与", text)


class PacketLimit(unittest.TestCase):
    def test_boundary_measures_real_text_after_selection(self):
        state = sample()
        task = state.tasks["A"]
        task.owner, task.tdd = "goal_backend", True
        from goalteams.graph_budget import DEFAULT_LIMITS
        task.budget = dict(DEFAULT_LIMITS, context_tokens=365)
        state.plan["graph"] = graph_contract.compile_state(state)
        for role in ("goal_backend", "goal_unit_test_runner"):
            actual = render.packet(state, task, "gt", "/project", member=role)
            estimate = (len(actual.encode("utf-8")) + 3) // 4
            if estimate > 365:
                with self.assertRaises(GTError):
                    graph_contract.context_receipt(state, task.id, actual)
            else:
                receipt = graph_contract.context_receipt(state, task.id, actual)
                self.assertEqual(receipt["estimated_tokens"], estimate)
        for tokens in (360, 365, 373):
            body = "字" * tokens + "x" * tokens
            if tokens > 365:
                with self.assertRaises(GTError):
                    graph_contract.context_receipt(state, task.id, body)
            else:
                receipt = graph_contract.context_receipt(state, task.id, body)
                self.assertEqual((receipt["bytes"], receipt["estimated_tokens"]), (4 * tokens, tokens))
