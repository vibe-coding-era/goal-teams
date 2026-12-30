"""Role and stage boundaries on the real member packet projection."""
import unittest

from tests.test_v295_graph_contract import sample
from goalteams import graph_contract, render


class PacketIsolation(unittest.TestCase):
    def setUp(self):
        self.state = sample()
        self.task = self.state.tasks["A"]
        self.task.owner = "goal_backend"
        self.task.validator = "goal_reviewer"
        self.task.tdd = True
        self.state.plan["graph"] = graph_contract.compile_state(self.state)

    def packet(self, member, phase=None):
        return render.packet(self.state, self.task, "gt", "/project", member=member, phase=phase)

    def test_review_cannot_take_ownership(self):
        text = self.packet("goal_reviewer")
        self.assertNotIn("gt task done", text, "reviewer can close the task")
        self.assertNotIn("gt tdd", text)
        self.assertIn("pass/fail", text)

    def test_runner_only_executes_frozen_step(self):
        text = self.packet("goal_unit_test_runner")
        self.assertNotIn("gt task done", text, "runner can close the task")
        self.assertNotIn("只改这些", text)
        self.assertNotIn("gt tdd green", text)
        self.assertIn("gt tdd red", text)

    def test_green_only_does_not_start_additional_commands(self):
        text = self.packet("goal_unit_test_runner", "green")
        self.assertNotIn("--kind affected", text, "green permits additional work")
        self.assertNotIn("gt tdd red", text)
        self.assertNotIn("gt task done", text)

    def test_owner_keeps_ordered_self_test(self):
        text = self.packet("goal_backend")
        self.assertLess(text.index("gt tdd red"), text.index("gt tdd green"))
        self.assertLess(text.index("gt tdd green"), text.index("--kind affected"))
