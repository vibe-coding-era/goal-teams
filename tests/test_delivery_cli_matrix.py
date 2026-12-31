"""Extra local coverage must not promote partial checks or count shared cases twice."""
import contextlib
import io
import json
import unittest
from unittest.mock import patch

from tools import acceptance


class DeliveryMatrix(unittest.TestCase):
    def test_partial_hosts_and_frozen_denominator(self):
        matrix = acceptance.load()
        records = {row["id"]: row for row in matrix["items"]}
        self.assertEqual(list(records), ["AC%02d" % i for i in range(1, 37)])
        retired = records["AC15"]
        self.assertEqual(retired["status"], "not_required")
        self.assertTrue(retired["reason"].strip())
        self.assertFalse(retired.get("tests"))
        for key, module in (("AC31", "test_delivery_routing_cases"), ("AC32", "test_delivery_loop")):
            with self.subTest(key=key):
                row = records[key]
                self.assertIn(module, matrix["closed_suites"])
                self.assertTrue(any(ref.startswith(module + ".") for ref in row["tests"]))
                green = dict.fromkeys(row["tests"], "passed")
                self.assertEqual(acceptance.settle(row, green), "partial")
                green[row["tests"][-1]] = "skipped"
                self.assertEqual(acceptance.settle(row, green), "not_run")

    def test_shared_case_runs_once_but_blocks_each_claim(self):
        matrix = acceptance.load()
        rows = matrix["items"]
        shared = rows[0]["tests"][0]
        rows[1]["tests"].append(shared)
        expected = {ref for row in rows for ref in row.get("tests", [])}
        outcomes = dict.fromkeys(expected, "passed")
        outcomes[shared] = "failed"
        stream = io.StringIO()
        with patch.object(acceptance, "load", return_value=matrix), \
                patch.object(acceptance, "run_tests", return_value=outcomes) as run, \
                contextlib.redirect_stdout(stream):
            self.assertEqual(acceptance.main(["--run", "--json"]), 1)
        run.assert_called_once_with(sorted(expected))
        settled = json.loads(stream.getvalue())
        self.assertEqual(len(settled), 36)
        self.assertEqual([row["actual"] for row in settled[:2]], ["failed", "failed"])
