"""A host must never inherit a different host's fixed model or a partial role."""
import hashlib
import json
import unittest

from tools import gen


class GeneratedRoles(unittest.TestCase):
    def test_host_model_is_not_broadcast(self):
        backend = next(m for m in gen.load_members() if m["name"] == "goal_backend")
        # A legacy single model must be explicitly attributed before emission.
        legacy = dict(backend, model="private-model-for-one-host")
        self.assertNotIn("private-model-for-one-host", gen.claude_agent(legacy),
                         "legacy model crossed host boundary")
        self.assertNotIn("private-model-for-one-host", gen.codex_agent(legacy))
        scoped = dict(backend, codex_model="cx-model", claude_model="cc-model")
        self.assertIn('model = "cx-model"', gen.codex_agent(scoped))
        self.assertNotIn("cc-model", gen.codex_agent(scoped))
        self.assertIn("cc-model", gen.claude_agent(scoped))
        self.assertNotIn("cx-model", gen.claude_agent(scoped))

    def test_installed_skill_has_one_verified_protocol_per_role(self):
        profiles = gen.SKILL / "scripts" / "goalteams" / "profiles"
        members = gen.load_members()
        self.assertEqual(len(members), 20)
        for role in members:
            meta = profiles / (role["name"] + ".json")
            self.assertTrue(meta.is_file(), "installed skill lacks role protocol")
            data = json.loads(meta.read_text(encoding="utf-8"))
            self.assertEqual(data["name"], role["name"])
            self.assertEqual(data["mode"], role["mode"])
            self.assertEqual(data["protocol_sha256"], hashlib.sha256(role["body"].encode()).hexdigest())
            self.assertEqual(meta.with_suffix(".md").read_text(encoding="utf-8"), role["body"])

    def test_ambiguous_source_is_rejected(self):
        with self.assertRaises(gen.GenError):
            gen.parse_frontmatter("---\nname: goal_a\nname: goal_b\n---\nbody\n", "ambiguous")


if __name__ == "__main__":
    unittest.main()
