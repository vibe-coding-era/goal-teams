"""Regression probes for AC settlement, not host or model results."""
import contextlib
import io
import json
import subprocess
import sys
import unittest
from unittest.mock import patch

from tools import acceptance


class Settlement(unittest.TestCase):
    def test_setup_is_not_a_test(self):
        with self.assertRaises(AttributeError):
            acceptance.resolve("test_delivery_acceptance.Settlement.setUp")

    def test_expected_failure_does_not_substantiate_a_pass(self):
        class Broken(unittest.TestCase):
            @unittest.expectedFailure
            def test_broken(self):
                self.fail("known issue")

        with patch.object(acceptance, "resolve", return_value=(Broken, "test_broken")):
            self.assertEqual(acceptance.run_tests(["probe"]), {"probe": "failed"})

    def test_zero_executions_are_not_a_pass(self):
        class Empty(unittest.TestCase):
            def run(self, result=None):
                return result

            def test_empty(self):
                self.fail("unreachable")

        with patch.object(acceptance, "resolve", return_value=(Empty, "test_empty")):
            self.assertEqual(acceptance.run_tests(["probe"]), {"probe": "failed"})

    def test_shared_reference_runs_once_without_corrupting_json(self):
        seen = []

        class Noisy(unittest.TestCase):
            def test_noisy(self):
                seen.append(True)
                print("extra application output")

        output = io.StringIO()
        with patch.object(acceptance, "resolve", return_value=(Noisy, "test_noisy")), contextlib.redirect_stdout(output):
            self.assertEqual(acceptance.run_tests(["probe", "probe"]), {"probe": "passed"})
        self.assertEqual(len(seen), 1)
        self.assertEqual(output.getvalue(), "")

    def test_parallel_json_keeps_the_matrix_and_serial_verdicts(self):
        # Start outside the parent test runner: spawn must also work on Windows.
        command = """
from tools import acceptance
data = acceptance.load()
for row in data['items']:
    if row['status'] != 'not_required':
        row['tests'] = ['test_delivery_baseline.DeliveryBaseline.test_reference_contract',
                        'test_delivery_baseline.DeliveryBaseline.test_economic_oracles']
acceptance.load = lambda: data
raise SystemExit(acceptance.main(['--run', '--json', '--jobs', '2']))
"""
        result = subprocess.run([sys.executable, "-c", command], cwd=acceptance.ROOT,
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = json.loads(result.stdout)
        self.assertEqual([r["id"] for r in rows], acceptance.EXPECTED_IDS)
        self.assertTrue(all(r["actual"] == r["status"] for r in rows))

    def test_invalid_worker_counts_are_rejected_before_running(self):
        with patch.object(acceptance, "run_tests") as run, contextlib.redirect_stderr(io.StringIO()):
            for value in ("-1", "0", "2.5"):
                with self.subTest(value=value), self.assertRaises(SystemExit) as exit_:
                    acceptance.main(["--run", "--jobs", value])
                self.assertEqual(exit_.exception.code, 2)
            run.assert_not_called()
