"""Adversarial acceptance for promotion. Synthetic data is never a release claim."""
import json
import tempfile
from pathlib import Path
import unittest

from tests import test_rsi_decision as fixtures
from tools import rsi


def evaluate(study):
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        m, runs, scores = study
        (root / "manifest.json").write_bytes(fixtures.encode(m))
        (root / "runs.jsonl").write_bytes(b"".join(fixtures.encode(x) + b"\n" for x in runs))
        (root / "scores.json").write_bytes(fixtures.encode(scores))
        pin = fixtures.digest(study) if m["origin"] == "real" else None
        return rsi.judge(root, pin)


class Protection(unittest.TestCase):
    def test_shared_blind_spot(self):
        trial = fixtures.trial()
        for proof in trial[2]["results"][:2]:
            proof["proof"]["observations"][1][1] = False
            fixtures.reseal(proof)
        result = evaluate(trial)
        self.assertEqual(result["candidate_decision"], "reject", "shared critical miss was promoted")
        self.assertIn("critical_miss", result["reason_codes"])

    def test_no_price_for_proposal_is_unknown(self):
        study = fixtures.two_generation_bundle()
        for batch in study[0]["batches"]:
            for receipt in batch["proposal_receipts"]:
                receipt.pop("fee", None)
                receipt.pop("source", None)
        fixtures.refreeze(study)
        result = evaluate(study)
        self.assertFalse(result["approval_eligible"], "unpriced proposal was promoted")

    def test_total_cost(self):
        study = fixtures.two_generation_bundle()
        m, runs, _ = study
        m["budget"] = 100
        for row in runs:
            row["trace"]["fee"] = 15
        for i, b in enumerate(m["batches"]):
            for proposal in b["proposal_receipts"]:
                proposal.update(fee=8 if i == 0 else 0, source="meter")
        fixtures.refreeze(study)
        result = evaluate(study)
        self.assertEqual(result["cost"]["known_fee"], 106)
        self.assertEqual(result["candidate_decision"], "reject")
        self.assertIn("over_budget", result["reason_codes"])
