import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from Scripts import release_verification as verification


TEMPLATE_IDENTIFIER = "A2CFE618-12AB-4937-B260-5CE009AC93E3"
SECOND_IDENTIFIER = "B3DFF729-23BC-4A48-91D4-6DF11BDA04F4"
RUNTIME = "com.apple.CoreSimulator.SimRuntime.iOS-27-0"
DEVICE_TYPE = "com.apple.CoreSimulator.SimDeviceType.iPhone-17"


class SimulatorDestinationTests(unittest.TestCase):

    def test_destination_resolves_unique_runtime_and_device_type(self):
        descriptor = verification.resolve_simulator_descriptor(
            "platform=iOS Simulator,name=iPhone 17,OS=27.0",
            {
                "devices": {
                    RUNTIME: [
                        {
                            "name": "iPhone 17",
                            "udid": TEMPLATE_IDENTIFIER,
                            "deviceTypeIdentifier": DEVICE_TYPE,
                            "isAvailable": True,
                        }
                    ]
                }
            },
        )

        self.assertEqual(descriptor["identifier"], TEMPLATE_IDENTIFIER)
        self.assertEqual(descriptor["runtime"], RUNTIME)
        self.assertEqual(descriptor["deviceTypeIdentifier"], DEVICE_TYPE)

    def test_destination_rejects_ambiguous_and_unavailable_matches(self):
        inventory = {
            "devices": {
                RUNTIME: [
                    {"name": "iPhone 17", "udid": TEMPLATE_IDENTIFIER, "deviceTypeIdentifier": DEVICE_TYPE},
                    {"name": "iPhone 17", "udid": SECOND_IDENTIFIER, "deviceTypeIdentifier": DEVICE_TYPE},
                ]
            }
        }

        with self.assertRaisesRegex(verification.VerificationError, "resolved to 2"):
            verification.resolve_simulator_descriptor(
                "platform=iOS Simulator,name=iPhone 17,OS=27.0", inventory
            )

        inventory["devices"][RUNTIME][1]["isAvailable"] = False
        self.assertEqual(
            verification.resolve_simulator_descriptor(
                "platform=iOS Simulator,name=iPhone 17,OS=27.0", inventory
            )["identifier"],
            TEMPLATE_IDENTIFIER,
        )

        inventory["devices"][RUNTIME][0]["isAvailable"] = False
        with self.assertRaisesRegex(verification.VerificationError, "resolved to 0 available devices"):
            verification.resolve_simulator_descriptor(
                "platform=iOS Simulator,name=iPhone 17,OS=27.0", inventory
            )


class SimulatorCommandTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory(prefix="pikadex-simulator-")
        self.root = Path(self.temporary_directory.name) / "verification"
        self.evidence = self.root / "evidence"
        self.evidence.mkdir(parents=True)
        self.runner = object.__new__(verification.VerificationRunner)
        self.runner.root = self.root
        self.runner.evidence = self.evidence
        self.runner.gates = {"preflight": {"status": "running"}}

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_modules_gate_order_matches_shared_execution_plan(self):
        runner = self.runner
        runner.configuration = verification._load_config()
        names = runner._planned_gate_names()
        self.assertEqual(len(names), len(set(names)))
        plan = [name for name, _ in runner._suite_plan()]
        self.assertEqual(plan[:1], ["execute_Modules"])
        self.assertNotIn("enumerate_Modules", names)
        self.assertEqual(plan, [
            "execute_Modules", "execute_PokedexTests",
            "execute_PokedexConcurrencyTests",
            "build_for_testing_DatabasePipelineTests",
            "execute_DatabasePipelineTests",
        ])
        self.assertEqual(names[names.index("pokedex_build") + 1:], [
            *plan, "source_database_integrity", "evidence_completeness",
        ])

    def test_destination_discovery_records_nonzero_exit_without_adding_timeout(self):
        gate = "stage_handoff_validation"
        self.runner.gates[gate] = {"status": "running"}
        log = self.evidence / "logs" / f"{gate}.log"
        log.parent.mkdir()
        with patch.object(verification.subprocess, "run", return_value=SimpleNamespace(
            returncode=3, stdout="", stderr="unavailable"
        )) as run:
            with self.assertRaisesRegex(verification.VerificationError, "Unable to list"):
                self.runner._resolve_simulator(log)
        self.assertIn("unavailable", log.read_text())
        self.assertNotIn("timeout", run.call_args.kwargs)


class PythonRegressionGateTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory(prefix="pikadex-python-regression-gate-")
        self.addCleanup(self.temporary_directory.cleanup)
        self.log = Path(self.temporary_directory.name) / "preflight.log"
        self.module_directory = Path(self.temporary_directory.name) / "modules"
        self.module_directory.mkdir()
        sys.path.insert(0, str(self.module_directory))
        self.addCleanup(self._remove_module_directory)

    def _remove_module_directory(self):
        if str(self.module_directory) in sys.path:
            sys.path.remove(str(self.module_directory))

    def _write_module(self, source):
        module_name = f"python_regression_fixture_{id(self):x}"
        module_path = self.module_directory / f"{module_name}.py"
        module_path.write_text(source, encoding="utf-8")
        self.addCleanup(sys.modules.pop, module_name, None)
        return module_name

    def _run_modules(self, module_names):
        runner = getattr(verification, "run_python_test_modules", None)
        self.assertTrue(callable(runner), "the shared Python test runner is not implemented")
        return runner(module_names, stream=io.StringIO())

    def test_python_runner_accepts_successful_module_and_reports_counts(self):
        module_name = self._write_module(
            "import unittest\n"
            "class RegressionTests(unittest.TestCase):\n"
            "    def test_passes(self):\n"
            "        self.assertTrue(True)\n"
        )

        exit_code, summary = self._run_modules((module_name,))

        self.assertEqual(exit_code, 0)
        self.assertEqual(summary["discovered"], 1)
        self.assertEqual(summary["moduleCounts"], {module_name: 1})
        self.assertEqual(summary["executed"], 1)
        self.assertEqual(summary["skipped"], 0)

    def test_python_runner_prints_machine_readable_per_module_counts(self):
        module_name = self._write_module(
            "import unittest\n"
            "class RegressionTests(unittest.TestCase):\n"
            "    def test_passes(self):\n"
            "        self.assertTrue(True)\n"
        )
        from Scripts import run_python_regression_tests

        output = io.StringIO()
        with patch.object(run_python_regression_tests, "PYTHON_REGRESSION_TEST_MODULES", (module_name,)):
            with redirect_stdout(output):
                exit_code = run_python_regression_tests.main()

        self.assertEqual(exit_code, 0)
        summary_line = next(
            line for line in output.getvalue().splitlines()
            if line.startswith("Python regression summary: ")
        )
        summary = json.loads(summary_line.partition(": ")[2])
        self.assertEqual(summary["moduleCounts"], {module_name: 1})
        self.assertEqual(summary["outcome"], "success")

    def test_python_runner_rejects_decorated_and_dynamic_skips(self):
        module_name = self._write_module(
            "import unittest\n"
            "class RegressionTests(unittest.TestCase):\n"
            "    @unittest.skip('decorated skip')\n"
            "    def test_decorated_skip(self):\n"
            "        self.fail('must not run')\n"
            "    def test_dynamic_skip(self):\n"
            "        self.skipTest('runtime condition')\n"
        )

        exit_code, summary = self._run_modules((module_name,))

        self.assertEqual(exit_code, 1)
        self.assertEqual(summary["discovered"], 2)
        self.assertEqual(summary["executed"], 0)
        self.assertEqual(summary["skipped"], 2)

    def test_python_runner_rejects_a_required_module_with_no_tests(self):
        module_name = self._write_module("VALUE = 1\n")

        exit_code, summary = self._run_modules((module_name,))

        self.assertEqual(exit_code, 1)
        self.assertEqual(summary["discovered"], 0)
        self.assertEqual(summary["emptyModules"], [module_name])

    def test_python_runner_preserves_test_failure_and_discovery_errors(self):
        failing_module = self._write_module(
            "import unittest\n"
            "class RegressionTests(unittest.TestCase):\n"
            "    def test_fails(self):\n"
            "        self.fail('expected failure')\n"
        )
        failure_code, failure_summary = self._run_modules((failing_module,))
        self.assertEqual(failure_code, 1)
        self.assertEqual(failure_summary["failures"], 1)

        missing_module = f"missing_python_regression_fixture_{id(self):x}"
        error_code, error_summary = self._run_modules((missing_module,))
        self.assertEqual(error_code, 1)
        self.assertGreaterEqual(error_summary["errors"], 1)

    def test_local_preflight_executes_and_retains_all_python_regression_modules(self):
        runner = object.__new__(verification.VerificationRunner)
        module_line = "Modules: " + ", ".join(verification.PYTHON_REGRESSION_TEST_MODULES)
        result = SimpleNamespace(returncode=0, stdout=f"{module_line}\nRan tests\n", stderr="")

        with patch.object(verification.subprocess, "run", return_value=result) as run:
            runner._verify_python_regression_tests(self.log)

        args = run.call_args.args[0]
        self.assertEqual(args, [sys.executable, "-m", "Scripts.run_python_regression_tests"])
        self.assertEqual(run.call_args.kwargs["cwd"], verification.REPOSITORY_ROOT)
        self.assertEqual(run.call_args.kwargs["env"]["PYTHONDONTWRITEBYTECODE"], "1")
        self.assertEqual(run.call_args.kwargs["timeout"], 900)
        self.assertIn(module_line, self.log.read_text(encoding="utf-8"))
        self.assertIn("Ran tests", self.log.read_text(encoding="utf-8"))

    def test_local_preflight_fails_when_a_python_regression_module_fails(self):
        runner = object.__new__(verification.VerificationRunner)
        result = SimpleNamespace(returncode=1, stdout="failure details", stderr="")

        with patch.object(verification.subprocess, "run", return_value=result):
            with self.assertRaisesRegex(verification.GateFailure, "exited with status 1"):
                runner._verify_python_regression_tests(self.log)

        self.assertIn("failure details", self.log.read_text(encoding="utf-8"))

    def test_hosted_preflight_fails_closed_without_successful_python_step(self):
        runner = object.__new__(verification.VerificationRunner)
        runner._workflow_identity = lambda: {"runId": "123", "runAttempt": "1"}
        runner._workflow_identity_is_complete = lambda _identity: True

        with patch.dict(os.environ, {"PIKADEX_PYTHON_TEST_STEP_OUTCOME": "failure"}), patch.object(
            verification.subprocess, "run"
        ) as run:
            with self.assertRaisesRegex(verification.GateFailure, "did not report success"):
                runner._verify_python_regression_tests(self.log)

        run.assert_not_called()
        self.assertIn("failure", self.log.read_text(encoding="utf-8"))

    def test_hosted_preflight_accepts_only_the_recorded_python_test_success(self):
        runner = object.__new__(verification.VerificationRunner)
        runner._workflow_identity = lambda: {"runId": "123", "runAttempt": "1"}
        runner._workflow_identity_is_complete = lambda _identity: True

        with patch.dict(os.environ, {"PIKADEX_PYTHON_TEST_STEP_OUTCOME": "success"}), patch.object(
            verification.subprocess, "run"
        ) as run:
            runner._verify_python_regression_tests(self.log)

        run.assert_not_called()
        self.assertIn("success", self.log.read_text(encoding="utf-8"))

    def test_ci_runs_shared_python_regression_runner_in_existing_step(self):
        workflow_path = Path(verification.__file__).resolve().parents[1] / ".github/workflows/ci.yml"
        workflow = workflow_path.read_text(encoding="utf-8")
        step_start = workflow.index("id: python_tests")
        step_start = workflow.rfind("      - name: Run release verifier Python tests", 0, step_start)
        block_end = workflow.index("\n      - name:", step_start + 1)
        step = workflow[step_start:block_end]

        self.assertIn("id: python_tests", step)
        self.assertIn("run: python3 -m Scripts.run_python_regression_tests", step)
        self.assertIn(
            "PIKADEX_PYTHON_TEST_STEP_OUTCOME: ${{ steps.python_tests.outcome }}",
            workflow,
        )


if __name__ == "__main__":
    unittest.main()
