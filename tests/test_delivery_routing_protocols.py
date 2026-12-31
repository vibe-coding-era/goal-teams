"""An installed agent must not add commands forbidden by a one-step dispatch."""
import unittest

from tools import gen


class ProtocolBoundaries(unittest.TestCase):
    def test_read_only_members_have_no_runner_or_signing_commands(self):
        for role in gen.load_members():
            if role["mode"] != "read-only":
                continue
            with self.subTest(role=role["name"]):
                self.assertNotRegex(role["body"], r"gt (?:run|tdd|task done|review)\b")
                self.assertIn("pass|fail", role["body"])

    def test_runner_commands_come_from_the_actual_step(self):
        for role in gen.load_members():
            if role["mode"] != "runner":
                continue
            with self.subTest(role=role["name"]):
                self.assertNotRegex(role["body"], r"gt (?:tdd (?:red|green)|task done|run [^\n]*--kind)\b")
                self.assertIn("packet", role["body"])


    def test_write_protocol_never_grants_an_unrequested_step(self):
        for role in gen.load_members():
            if role["mode"] == "write":
                with self.subTest(role=role["name"]):
                    self.assertNotRegex(role["body"], r"gt (?:tdd (?:red|green)|task (?:start|done)|run [^\n]*--kind)\b")
