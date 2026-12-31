"""Offline controls for independent critical coverage and proposal cost accounting."""
import unittest

from tests.test_delivery_outcomes import evaluate
from tests.test_rsi_decision import refreeze, reseal, two_generation_bundle


class ProposalCosts(unittest.TestCase):
    def test_second_generation_shared_miss_still_stops(self):
        study = two_generation_bundle()
        for score in study[2]["results"][:3]:
            score["proof"]["observations"][-1][1] = False
            reseal(score)
        result = evaluate(study)
        self.assertEqual(result["candidate_decision"], "reject")
        self.assertTrue(result["stop"])
        self.assertEqual(result["cases"][0]["critical_miss"], ["N0.a"])
        self.assertEqual(result["cases"][0]["critical_loss"], [])

    def test_sourced_zero_fee_is_not_missing(self):
        study = two_generation_bundle()
        for batch in study[0]["batches"]:
            for receipt in batch["proposal_receipts"]:
                receipt.update(fee=0, source="meter")
        refreeze(study)
        result = evaluate(study)
        self.assertTrue(result["approval_eligible"])
        self.assertEqual(result["cost"]["fee"], 60)
        self.assertEqual(result["cost"]["units"], 62)
        study[0]["batches"][0]["proposal_receipts"][0].pop("source")
        refreeze(study)
        held = evaluate(study)
        self.assertEqual(held["candidate_decision"], "hold")
        self.assertIn("unknown_cost", held["reason_codes"])
        self.assertIsNone(held["cost"]["fee"])
        self.assertEqual(held["cost"]["known_fee"], 60)

    def test_distinct_fees_even_with_one_meter_and_one_shared_charge(self):
        study = two_generation_bundle()
        for batch in study[0]["batches"]:
            for receipt in batch["proposal_receipts"]:
                receipt.update(fee=10, source="meter")
        receipt = study[0]["batches"][0]["proposal_receipts"][0]
        receipt["charge_id"] = study[1][0]["trace"]["charge_id"] = "item-1"
        refreeze(study)
        result = evaluate(study)
        self.assertEqual(result["cost"]["known_fee"], 90)
        self.assertEqual(result["cost"]["fee"], 90)
        self.assertEqual(result["cost"]["proposals"][0]["fee"], 10)
        receipt["fee"] = 11
        refreeze(study)
        result = evaluate(study)
        self.assertFalse(result["approval_eligible"])
        self.assertIn("conflicting_fee", result["reason_codes"])
        self.assertEqual(result["cost"]["known_fee"], 91)
        self.assertIsNone(result["cost"]["fee"])

    def test_duplicate_slot_cannot_conceal_or_double_charge_proposals(self):
        study = two_generation_bundle()
        for batch in study[0]["batches"]:
            for receipt in batch["proposal_receipts"]:
                receipt.update(fee=11, source="meter")
        study[0]["budget"] = 100
        refreeze(study)
        study[1].append(study[1][-1])
        result = evaluate(study)
        self.assertEqual(result["study_status"], "invalid")
        self.assertIn("duplicate_slot", result["reason_codes"])
        self.assertIn("over_budget", result["reason_codes"])
        self.assertEqual(result["cost"]["known_fee"], 104)
        self.assertIsNone(result["cost"]["fee"])

    def test_bad_proposal_cannot_hide_a_known_overrun(self):
        study = two_generation_bundle()
        study[0]["budget"] = 55
        study[0]["batches"][0]["proposal_receipts"][0]["fee"] = False
        refreeze(study)
        result = evaluate(study)
        self.assertEqual(result["study_status"], "invalid")
        self.assertEqual(result["cost"]["known_fee"], 60)
        self.assertIn("over_budget", result["reason_codes"])
