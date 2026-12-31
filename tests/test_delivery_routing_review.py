"""Regression checks for per-action availability and strict request metadata."""
import unittest

from tests.test_delivery_routing_cases import req
from goalteams import selection
from goalteams.util import GTError


class RoutingReview(unittest.TestCase):
    def test_shared_but_unavailable_option_is_not_a_shared_route(self):
        rules = [{"action": "red", "models": ["X", "Y"]},
                 {"action": "implement", "models": ["Y", "Z"]}]
        catalog = {"X": {"verified": True}, "Z": {"verified": True}}
        request = req(actions=["red", "implement"], catalog=catalog)
        for unavailable in (None, {"verified": False}, {"verified": True, "route": "bridge"}):
            if unavailable:
                catalog["Y"] = unavailable
            try:
                choices = selection.plan(request, rules)
            except GTError as exc:
                self.fail("available X and Z must be split, not rejected: %s" % exc)
            self.assertEqual([(x["actions"], x["requested"]) for x in choices],
                             [(["red"], "X"), (["implement"], "Z")])
            with self.assertRaises(GTError):
                selection.select(request, rules)
        catalog["Y"] = {"verified": True}
        self.assertEqual(selection.select(request, rules)["requested"], "Y")
        with self.assertRaises(GTError):
            selection.plan(dict(request, catalog={"X": {"verified": True}}), rules)

    def test_reserved_inheritance_cannot_alias_a_model(self):
        for name, target in (("Astra", "inherit"), ("inherit", "Astra")):
            with self.subTest(name=name), self.assertRaises(GTError):
                selection.select(req(model=name, aliases={name: target}))
        self.assertEqual(selection.select(req(model="inherit"))["requested"], "inherit")

    def test_permission_and_availability_are_boolean(self):
        for key in ("authorized", "available"):
            for value in (False, 0, 1, None, "false", {}, []):
                with self.subTest(key=key, value=value), self.assertRaises(GTError):
                    selection.select(req(**{key: value}))
        self.assertEqual(selection.select(req(authorized=True, available=True))["requested"], "inherit")
