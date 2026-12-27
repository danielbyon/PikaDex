import errno
import hashlib
import io
import json
from contextlib import redirect_stderr
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from Scripts import release_verification as verification


class SourceProvenanceTests(unittest.TestCase):
    def test_source_provenance_preserves_dotfile_paths_and_hashes(self):
        with tempfile.TemporaryDirectory(prefix="pokedex-source-provenance-", dir="/private/tmp") as temporary_root:
            repository = Path(temporary_root)
            workflow = repository / ".github/workflows/ci.yml"
            workflow.parent.mkdir(parents=True)
            workflow.write_text("workflow contents\n", encoding="utf-8")
            expected_status = " M .github/workflows/ci.yml\n"

            def git_result(args, **_kwargs):
                if args[3] == "status":
                    stdout = expected_status
                elif args[3:5] == ["rev-parse", "HEAD"]:
                    stdout = "dc5166a889fa87c0b12ec1d0161cd66893f030b0\n"
                elif args[3:5] == ["branch", "--show-current"]:
                    stdout = "codex/issue-10-ci-parity\n"
                else:
                    raise AssertionError(f"Unexpected Git command: {args[3:]}")
                return Mock(returncode=0, stdout=stdout, stderr="")

            with (
                patch.object(verification, "REPOSITORY_ROOT", repository),
                patch.object(verification.subprocess, "run", side_effect=git_result),
            ):
                provenance = verification.VerificationRunner.__new__(verification.VerificationRunner)._source_provenance()

        self.assertEqual(provenance["changedPaths"], [{
            "status": " M",
            "path": ".github/workflows/ci.yml",
            "sha256": hashlib.sha256(b"workflow contents\n").hexdigest(),
        }])
        self.assertEqual(provenance["statusSha256"], hashlib.sha256(expected_status.encode()).hexdigest())


class ModulesNativePlanTests(unittest.TestCase):
    def setUp(self):
        self.suite = next(
            suite for suite in verification._load_config()["suites"] if suite["name"] == "Modules"
        )

    def test_checked_in_plan_replaces_source_and_compiled_case_inventory(self):
        record = verification.verify_scheme_and_target_membership(
            verification.REPOSITORY_ROOT, self.suite
        )

        self.assertEqual(record["testPlan"], "ModulesNative")
        self.assertEqual(record["testPlanConfiguration"], "Debug")
        self.assertEqual(
            {target["targetName"] for target in record["targets"]},
            {
                "PokedexUIComponentTests",
                "DesignSystemTests",
                "PokedexCoreTests",
                "PokedexFeaturesTests",
                "PokedexRenderingTests",
            },
        )
        self.assertNotIn("sourceTests", record)

    def test_scheme_test_action_configuration_matches_plan_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / self.suite["testPlanPath"]).write_bytes(
                (verification.REPOSITORY_ROOT / self.suite["testPlanPath"]).read_bytes()
            )
            scheme_root = root / "schemes"
            scheme_root.mkdir()
            scheme_path = scheme_root / "Modules.xcscheme"
            scheme_path.write_text(
                "<Scheme><TestAction buildConfiguration=\"Release\">"
                "<TestPlans><TestPlanReference reference=\"container:ModulesNative.xctestplan\" "
                "default=\"YES\" /></TestPlans></TestAction></Scheme>",
                encoding="utf-8",
            )
            with patch.object(verification, "SCHEME_ROOT", scheme_root):
                with self.assertRaisesRegex(verification.VerificationError, "configuration"):
                    verification.verify_scheme_and_target_membership(root, self.suite)

    def test_plan_rejects_filters_and_target_drift(self):
        original = json.loads((verification.REPOSITORY_ROOT / "ModulesNative.xctestplan").read_text())
        for mutate, message in (
            (lambda plan: plan["testTargets"][0].update(skippedTests=["SomeTests/testOne"]), "filters"),
            (lambda plan: plan["testTargets"][0]["target"].update(identifier="OTHER"), "targets differ"),
        ):
            with self.subTest(message=message), tempfile.TemporaryDirectory() as directory:
                plan = json.loads(json.dumps(original))
                mutate(plan)
                path = Path(directory) / "ModulesNative.xctestplan"
                path.write_text(json.dumps(plan), encoding="utf-8")
                with self.assertRaisesRegex(verification.VerificationError, message):
                    verification._validate_test_plan(self.suite, path)


class ModulesNativeResultEvidenceTests(unittest.TestCase):
    target_names = (
        "PokedexUIComponentTests",
        "DesignSystemTests",
        "PokedexCoreTests",
        "PokedexFeaturesTests",
        "PokedexRenderingTests",
    )

    def expected_context(self):
        return {
            "testPlan": "ModulesNative",
            "configurationName": "Debug",
            "device": {
                "deviceId": "simulator-id",
                "deviceName": "iPhone 17",
                "platform": "iOS Simulator",
                "osVersion": "27.0",
                "osBuildNumber": "24A434",
            },
        }

    def documents(self):
        tests = {
            "devices": [{
                "deviceId": "simulator-id",
                "deviceName": "iPhone 17",
                "platform": "iOS Simulator",
                "osVersion": "27.0",
                "osBuildNumber": "24A434",
            }],
            "testPlanConfigurations": [{
                "configurationId": "1",
                "configurationName": "Debug",
            }],
            "testNodes": [
                {
                    "nodeType": "Test Plan",
                    "name": "ModulesNative",
                    "result": "Passed",
                    "children": [
                        {
                            "nodeType": "Unit test bundle",
                            "name": f"{name}.xctest",
                            "result": "Passed",
                            "children": [
                                {
                                    "nodeType": "Test Suite",
                                    "name": f"{name} suite",
                                    "result": "Passed",
                                    "children": [
                                        {"nodeType": "Test Case", "name": "testOne", "result": "Passed"}
                                    ],
                                }
                            ],
                        }
                        for name in self.target_names
                    ],
                }
            ]
        }
        summary = {
            "result": "Passed",
            "totalTestCount": 5,
            "passedTests": 5,
            "failedTests": 0,
            "skippedTests": 0,
            "devicesAndConfigurations": [{
                "device": {
                    "deviceId": "simulator-id",
                    "deviceName": "iPhone 17",
                    "platform": "iOS Simulator",
                    "osVersion": "27.0",
                    "osBuildNumber": "24A434",
                },
                "failedTests": 0,
                "skippedTests": 0,
                "testPlanConfiguration": {
                    "configurationId": "1",
                    "configurationName": "Debug",
                },
            }],
        }
        targets = [{"targetName": name} for name in self.target_names]
        return tests, summary, targets

    def test_all_required_bundles_need_nonempty_successful_results(self):
        tests, summary, targets = self.documents()

        result = verification._native_result_evidence(
            tests, summary, targets, self.expected_context()
        )

        self.assertTrue(result["valid"], result)
        self.assertEqual(len(result["bundles"]), 5)
        self.assertTrue(all(bundle["hasExecutedTest"] for bundle in result["bundles"]))

    def test_missing_bundle_and_empty_bundle_fail_closed(self):
        tests, summary, targets = self.documents()
        del tests["testNodes"][0]["children"][0]
        result = verification._native_result_evidence(
            tests, summary, targets, self.expected_context()
        )
        self.assertFalse(result["valid"])
        self.assertTrue(any("every required" in issue for issue in result["issues"]))

        tests, summary, targets = self.documents()
        tests["testNodes"][0]["children"][0]["children"] = []
        result = verification._native_result_evidence(
            tests, summary, targets, self.expected_context()
        )
        self.assertFalse(result["valid"])
        self.assertTrue(any("no executed test case" in issue for issue in result["issues"]))

    def test_any_reported_skip_or_failure_fails_even_when_other_results_pass(self):
        tests, summary, targets = self.documents()
        tests["testNodes"][0]["children"][0]["children"][0]["children"][0]["result"] = "Skipped"
        result = verification._native_result_evidence(
            tests, summary, targets, self.expected_context()
        )
        self.assertFalse(result["valid"])
        self.assertTrue(any("Skipped" in issue for issue in result["issues"]))

        tests, summary, targets = self.documents()
        tests["testNodes"][0]["children"][0]["children"][0]["children"][0]["result"] = "Failed"
        summary["result"] = "Failed"
        summary["passedTests"] = 4
        summary["failedTests"] = 1
        result = verification._native_result_evidence(
            tests, summary, targets, self.expected_context()
        )
        self.assertFalse(result["valid"])
        self.assertTrue(any("Failed" in issue or "failed" in issue for issue in result["issues"]))

    def test_aggregate_skip_and_empty_summary_fail_closed(self):
        tests, summary, targets = self.documents()
        summary.update(totalTestCount=5, passedTests=4, skippedTests=1)
        result = verification._native_result_evidence(
            tests, summary, targets, self.expected_context()
        )
        self.assertFalse(result["valid"])
        self.assertTrue(any("skipped tests" in issue for issue in result["issues"]))

        tests, summary, targets = self.documents()
        summary.update(totalTestCount=0, passedTests=0)
        result = verification._native_result_evidence(
            tests, summary, targets, self.expected_context()
        )
        self.assertFalse(result["valid"])
        self.assertTrue(any("no executed tests" in issue for issue in result["issues"]))

    def test_native_plan_configuration_and_destination_must_match(self):
        changes = (
            ("plan", lambda tests, _summary: tests["testNodes"][0].update(name="OtherPlan"), "test plan"),
            ("configuration", lambda tests, _summary: tests["testPlanConfigurations"][0].update(configurationName="Release"), "configuration"),
            ("destination", lambda tests, _summary: tests["devices"][0].update(deviceId="other-simulator"), "destination"),
            ("summary destination", lambda _tests, summary: summary["devicesAndConfigurations"][0]["device"].update(deviceName="Other iPhone"), "summary destination"),
        )
        for label, mutate, issue_text in changes:
            with self.subTest(metadata=label):
                tests, summary, targets = self.documents()
                mutate(tests, summary)
                result = verification._native_result_evidence(
                    tests, summary, targets, self.expected_context()
                )
                self.assertFalse(result["valid"], result)
                self.assertTrue(any(issue_text in issue for issue in result["issues"]), result)

    def test_missing_or_malformed_skip_count_is_not_an_explicit_skip(self):
        for value in (None, "1"):
            with self.subTest(skip_count=value):
                tests, summary, targets = self.documents()
                if value is None:
                    del summary["skippedTests"]
                else:
                    summary["skippedTests"] = value
                result = verification._native_result_evidence(
                    tests, summary, targets, self.expected_context()
                )
                self.assertFalse(result["valid"], result)
                self.assertFalse(result["explicitSkip"], result)
                self.assertTrue(any("valid skippedTests" in issue for issue in result["issues"]))

    def test_explicit_summary_skip_is_reported_as_skip(self):
        tests, summary, targets = self.documents()
        summary["skippedTests"] = 1
        result = verification._native_result_evidence(
            tests, summary, targets, self.expected_context()
        )
        self.assertFalse(result["valid"], result)
        self.assertTrue(result["explicitSkip"], result)

    def test_destination_failure_or_skip_count_overrides_green_aggregate(self):
        for key, flag, issue_text in (
            ("failedTests", "explicitFailure", "reported 1 failed tests"),
            ("skippedTests", "explicitSkip", "reported 1 skipped tests"),
        ):
            with self.subTest(count=key):
                tests, summary, targets = self.documents()
                summary["devicesAndConfigurations"][0][key] = 1
                result = verification._native_result_evidence(
                    tests, summary, targets, self.expected_context()
                )
                self.assertFalse(result["valid"], result)
                self.assertTrue(result[flag], result)
                self.assertTrue(any(issue_text in issue for issue in result["issues"]), result)

    def test_malformed_destination_failure_or_skip_count_is_invalid(self):
        for key in ("failedTests", "skippedTests"):
            with self.subTest(count=key):
                tests, summary, targets = self.documents()
                summary["devicesAndConfigurations"][0][key] = "0"
                result = verification._native_result_evidence(
                    tests, summary, targets, self.expected_context()
                )
                self.assertFalse(result["valid"], result)
                self.assertTrue(any(f"invalid {key} count" in issue for issue in result["issues"]))


class ModulesNativeExecutionTests(unittest.TestCase):
    target_names = ModulesNativeResultEvidenceTests.target_names

    def make_runner(self, evidence, tests_document, summary_document, *, exit_code=0, log_text="native test log\n"):
        runner = verification.VerificationRunner.__new__(verification.VerificationRunner)
        runner.evidence = evidence
        runner.provenance = {}
        runner.manifest = {}
        runner.first_failure = None
        runner.work = evidence / "work"
        runner.derived_data = evidence / "work/DerivedData"
        runner.candidate = evidence / "work/candidate/Pokedex.sqlite"
        runner.simulator_destination = "platform=iOS Simulator,id=simulator-id"
        runner.simulator_info = {
            "identifier": "simulator-id",
            "name": "iPhone 17",
            "runtime": "com.apple.CoreSimulator.SimRuntime.iOS-27-0",
        }
        runner.suite_records = {
            "Modules": {
                "targets": [{"targetName": name, "targetIdentifier": name} for name in self.target_names],
                "testPlan": "ModulesNative",
                "testPlanConfiguration": "Debug",
            }
        }
        runner._write_manifest = lambda: None
        runner._check_modules_inputs = lambda: None
        runner._verify_packaged_candidate = Mock()
        runner._reference_artifacts = lambda: {"pair": {
            "nativeSha256": "a" * 64, "descriptorSha256": "b" * 64,
        }}
        result_bundle = evidence / "results/Modules.xcresult"

        def run_process(_args, _log, *, env=None):
            result_bundle.mkdir(parents=True, exist_ok=True)
            return exit_code

        documents = {"tests": tests_document, "summary": summary_document}
        runner._semantic_export_bytes = {}
        runner._run_process = run_process
        def export_xcresult(_bundle, kind, name, _log):
            destination = evidence / "results" / f"{name}-{kind}.json"
            destination.parent.mkdir(parents=True, exist_ok=True)
            raw = json.dumps(documents[kind]).encode("utf-8")
            destination.write_bytes(raw)
            runner._semantic_export_bytes[(name, kind)] = raw
            return documents[kind]

        runner._export_xcresult = export_xcresult
        log = evidence / "logs/execute_Modules.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(log_text, encoding="utf-8")
        return runner, log

    def test_app_widget_and_concurrency_use_their_native_plans(self):
        for suite in verification._load_config()["suites"]:
            if suite["name"] not in ("PokedexTests", "PokedexConcurrencyTests"):
                continue
            with self.subTest(name=suite["name"]), tempfile.TemporaryDirectory() as directory:
                evidence = Path(directory)
                selection = verification.verify_scheme_and_target_membership(verification.REPOSITORY_ROOT, suite)
                fixture = ModulesNativeResultEvidenceTests()
                fixture.target_names = [target["targetName"] for target in selection["targets"]]
                tests, summary, _ = fixture.documents()
                tests["testNodes"][0]["name"] = suite["testPlan"]
                summary.update(totalTestCount=len(fixture.target_names), passedTests=len(fixture.target_names))
                runner, log = self.make_runner(evidence, tests, summary)
                runner.suite_records = {suite["name"]: selection}
                runner._run_process = Mock(return_value=0)
                runner._execute_suite(suite, log)
                runner._run_process.assert_called_once()
                command = runner._run_process.call_args.args[0]
                self.assertEqual(command[1], "test")
                self.assertEqual(command[command.index("-testPlan") + 1], suite["testPlan"])
                self.assertEqual(command[command.index("-destination") + 1], runner.simulator_destination)
                self.assertTrue(selection["resultVerification"]["valid"])
                runner._verify_packaged_candidate.assert_called_once_with(log, "ios-simulator")

    def test_existing_bundle_blocks_execution(self):
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory)
            runner, log = self.make_runner(evidence, None, None)
            runner._run_process = Mock()
            (evidence / "results/Modules.xcresult").mkdir(parents=True)
            with self.assertRaisesRegex(verification.GateFailure, "existing result bundle"):
                runner._execute_suite({"name": "Modules", "platform": "ios-simulator"}, log)
            runner._run_process.assert_not_called()

    def test_execution_records_native_plan_evidence_without_case_reconciliation(self):
        tests, summary, _targets = ModulesNativeResultEvidenceTests().documents()
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory) / "evidence"
            runner, log = self.make_runner(evidence, tests, summary)

            runner._execute_suite(
                {"name": "Modules", "scheme": "Modules", "platform": "ios-simulator",
                 "testPlan": "ModulesNative"},
                log,
            )

            result = runner.suite_records["Modules"]["resultVerification"]
            self.assertTrue(result["valid"])
            self.assertNotIn("fallbackNotes", result)
            self.assertNotIn("verification", result)

    def test_nonzero_command_failure_precedes_export_failure(self):
        tests, summary, _targets = ModulesNativeResultEvidenceTests().documents()
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory) / "evidence"
            runner, log = self.make_runner(
                evidence, tests, summary, exit_code=65,
                log_text="Test Case 'StoreTests.testFailure' failed\n",
            )
            runner.gates = {"execute_Modules": {"status": "running"}}
            runner.gate_names = ["execute_Modules"]
            runner._export_xcresult = Mock(side_effect=OSError("export disk error"))

            self.assertFalse(runner._gate("execute_Modules", lambda path: runner._execute_suite(
                {"name": "Modules", "scheme": "Modules", "platform": "ios-simulator",
                 "testPlan": "ModulesNative"}, path
            )))

            self.assertEqual(runner.first_failure["failureKind"], "test_failure")
            self.assertEqual(runner.first_failure["exitCode"], 65)
            self.assertEqual(runner.suite_records["Modules"]["commandState"], "terminal")
            self.assertTrue(runner.manifest["secondaryFailures"])

    def test_nonzero_command_failure_with_successful_exports_is_not_duplicated(self):
        tests, summary, _targets = ModulesNativeResultEvidenceTests().documents()
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory) / "evidence"
            runner, log = self.make_runner(evidence, tests, summary, exit_code=-15)
            runner.gates = {"execute_Modules": {"status": "running"}}
            runner.gate_names = ["execute_Modules"]

            self.assertFalse(runner._gate("execute_Modules", lambda path: runner._execute_suite(
                {"name": "Modules", "scheme": "Modules", "platform": "ios-simulator",
                 "testPlan": "ModulesNative"}, path
            )))
            self.assertEqual(runner.first_failure["gate"], "execute_Modules")
            self.assertEqual(runner.first_failure["exitCode"], 1)
            self.assertEqual(runner.suite_records["Modules"]["commandExitCode"], -15)
            self.assertEqual(runner.suite_records["Modules"]["commandFailure"]["exitCode"], 1)
            self.assertEqual(runner.manifest.get("secondaryFailures", []), [])

    def test_recognized_native_failure_refines_nonzero_command_without_secondary(self):
        tests, summary, _targets = ModulesNativeResultEvidenceTests().documents()
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory) / "evidence"
            runner, log = self.make_runner(
                evidence, tests, summary, exit_code=65,
                log_text="Test Case 'StoreTests.testFailure' failed (1 failure)\n",
            )
            runner.gates = {"execute_Modules": {"status": "running"}}
            runner.gate_names = ["execute_Modules"]

            self.assertFalse(runner._gate("execute_Modules", lambda path: runner._execute_suite(
                {"name": "Modules", "scheme": "Modules", "platform": "ios-simulator",
                 "testPlan": "ModulesNative"}, path
            )))
            self.assertEqual(runner.first_failure["failureKind"], "test_failure")
            self.assertEqual(runner.first_failure["exitCode"], 65)
            self.assertEqual(runner.manifest.get("secondaryFailures", []), [])

    def test_explicit_native_skip_refines_unclassified_nonzero_command_without_secondary(self):
        tests, summary, _targets = ModulesNativeResultEvidenceTests().documents()
        summary["skippedTests"] = 1
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory) / "evidence"
            runner, log = self.make_runner(evidence, tests, summary, exit_code=65, log_text="")
            runner.gates = {"execute_Modules": {"status": "running"}}
            runner.gate_names = ["execute_Modules"]

            self.assertFalse(runner._gate("execute_Modules", lambda path: runner._execute_suite(
                {"name": "Modules", "scheme": "Modules", "platform": "ios-simulator",
                 "testPlan": "ModulesNative"}, path
            )))
            self.assertEqual(runner.first_failure["failureKind"], "unexpected_skip")
            self.assertEqual(runner.first_failure["exitCode"], 65)
            self.assertEqual(runner.manifest.get("secondaryFailures", []), [])

    def test_unclassified_nonzero_with_malformed_result_keeps_evidence_error_secondary(self):
        tests, summary, _targets = ModulesNativeResultEvidenceTests().documents()
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory) / "evidence"
            runner, log = self.make_runner(evidence, None, summary, exit_code=-15)
            runner.gates = {"execute_Modules": {"status": "running"}}
            runner.gate_names = ["execute_Modules"]
            malformed_tests = dict(tests)
            malformed_summary = dict(summary)
            malformed_summary["devicesAndConfigurations"] = [dict(summary["devicesAndConfigurations"][0])]
            malformed_summary["devicesAndConfigurations"][0]["skippedTests"] = "0"
            runner._export_xcresult = Mock(side_effect=lambda _bundle, kind, name, _log:
                malformed_tests if kind == "tests" else malformed_summary)
            self.assertFalse(runner._gate("execute_Modules", lambda path: runner._execute_suite(
                {"name": "Modules", "scheme": "Modules", "platform": "ios-simulator",
                 "testPlan": "ModulesNative"}, path
            )))
            self.assertEqual(runner.first_failure["failureKind"], "command_failure")
            self.assertEqual(runner.first_failure["exitCode"], 1)
            self.assertEqual(runner.suite_records["Modules"]["commandExitCode"], -15)
            self.assertEqual(len(runner.manifest["secondaryFailures"]), 1)
            self.assertIn("invalid", runner.manifest["secondaryFailures"][0]["message"].lower())

    def test_terminal_receipt_is_written_before_native_export(self):
        tests, summary, _targets = ModulesNativeResultEvidenceTests().documents()
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory) / "evidence"
            runner, log = self.make_runner(evidence, tests, summary)
            receipt_states = []

            def write_receipt():
                receipt_states.append(runner.suite_records["Modules"].get("commandState"))

            runner._write_manifest = write_receipt
            original_export = runner._export_xcresult

            def verify_receipt_before_export(bundle, kind, name, export_log):
                self.assertEqual(runner.suite_records[name]["commandState"], "terminal")
                self.assertEqual(runner.suite_records[name]["commandExitCode"], 0)
                return original_export(bundle, kind, name, export_log)

            runner._export_xcresult = verify_receipt_before_export
            runner._execute_suite(
                {"name": "Modules", "scheme": "Modules", "platform": "ios-simulator",
                 "testPlan": "ModulesNative"}, log
            )
            self.assertEqual(receipt_states, ["running", "terminal", "terminal", "terminal"])

    def test_export_mutation_after_parse_is_detected_by_finalizer_digest(self):
        tests, summary, _targets = ModulesNativeResultEvidenceTests().documents()
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory) / "evidence"
            runner, log = self.make_runner(evidence, tests, summary)
            export = runner._export_xcresult
            mutated = False

            def mutate_after_parse(bundle, kind, name, export_log):
                nonlocal mutated
                result = export(bundle, kind, name, export_log)
                if kind == "tests" and not mutated:
                    mutated = True
                    (evidence / "results" / f"{name}-{kind}.json").write_bytes(b"same semantic JSON with different whitespace\n")
                return result

            runner._export_xcresult = mutate_after_parse
            runner._execute_suite(
                {"name": "Modules", "scheme": "Modules", "platform": "ios-simulator",
                 "testPlan": "ModulesNative"}, log
            )
            runner.configuration = {"suites": [{"name": "Modules", "platform": "ios-simulator"}]}
            runner.gate_names = ["execute_Modules"]
            runner.gates = {"execute_Modules": {"status": "passed"}}
            for path in ("manifest.json", "provenance.json", "toolchain.json"):
                (evidence / path).write_text("{}", encoding="utf-8")
            gate_log = evidence / "logs/execute_Modules.log"
            gate_log.with_suffix(".exit").write_text("0\n", encoding="utf-8")
            with self.assertRaises(verification.GateFailure):
                runner._evidence_completeness(evidence / "finalizer.log")
            report = json.loads((evidence / "evidence-completeness.json").read_text())
            self.assertTrue(any("changed semantic export" in item for item in report["invalidRequiredEvidence"]))

    def test_receipt_write_failure_keeps_observed_terminal_status_in_memory(self):
        tests, summary, _targets = ModulesNativeResultEvidenceTests().documents()
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory) / "evidence"
            runner, log = self.make_runner(evidence, tests, summary)
            writes = 0

            def fail_terminal_write():
                nonlocal writes
                writes += 1
                if writes == 2:
                    raise OSError("receipt storage failure")

            runner._write_manifest = fail_terminal_write
            with self.assertRaisesRegex(OSError, "receipt storage failure"):
                runner._execute_suite(
                    {"name": "Modules", "scheme": "Modules", "platform": "ios-simulator",
                     "testPlan": "ModulesNative"}, log
                )
            self.assertEqual(runner.suite_records["Modules"]["commandState"], "terminal")
            self.assertEqual(runner.suite_records["Modules"]["commandExitCode"], 0)

    def test_passing_console_log_cannot_replace_missing_native_result(self):
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory) / "evidence"
            runner, log = self.make_runner(evidence, None, None)

            with self.assertRaises(verification.GateFailure) as raised:
                runner._execute_suite(
                    {"name": "Modules", "scheme": "Modules", "platform": "ios-simulator",
                     "testPlan": "ModulesNative"},
                    log,
                )

            result = runner.suite_records["Modules"]["resultVerification"]
            self.assertEqual(raised.exception.exit_code, 1)
            self.assertFalse(result["valid"])
            self.assertNotIn("fallbackNotes", result)

    def test_missing_skip_count_is_invalid_evidence_not_an_explicit_skip(self):
        tests, summary, _targets = ModulesNativeResultEvidenceTests().documents()
        del summary["skippedTests"]
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory) / "evidence"
            runner, log = self.make_runner(evidence, tests, summary)

            with self.assertRaises(verification.GateFailure) as raised:
                runner._execute_suite(
                    {"name": "Modules", "scheme": "Modules", "platform": "ios-simulator",
                     "testPlan": "ModulesNative"},
                    log,
                )

            self.assertEqual(raised.exception.failure_kind, "evidence_invalid")
            result = runner.suite_records["Modules"]["resultVerification"]
            self.assertFalse(result["explicitSkip"])

    def test_explicit_skip_is_classified_as_unexpected_skip(self):
        tests, summary, _targets = ModulesNativeResultEvidenceTests().documents()
        summary["skippedTests"] = 1
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory) / "evidence"
            runner, log = self.make_runner(evidence, tests, summary)

            with self.assertRaises(verification.GateFailure) as raised:
                runner._execute_suite(
                    {"name": "Modules", "scheme": "Modules", "platform": "ios-simulator",
                     "testPlan": "ModulesNative"},
                    log,
                )

            self.assertEqual(raised.exception.failure_kind, "unexpected_skip")

    def test_recognized_command_failure_precedes_explicit_skip(self):
        tests, summary, _targets = ModulesNativeResultEvidenceTests().documents()
        summary["skippedTests"] = 1
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory) / "evidence"
            runner, log = self.make_runner(
                evidence,
                tests,
                summary,
                exit_code=65,
                log_text="Test Case '-[PokedexCoreTests Example testOne]' failed (0.001 seconds).\n",
            )

            with self.assertRaises(verification.GateFailure) as raised:
                runner._execute_suite(
                    {"name": "Modules", "scheme": "Modules", "platform": "ios-simulator",
                     "testPlan": "ModulesNative"},
                    log,
                )

            self.assertEqual(raised.exception.failure_kind, "test_failure")

    def test_destination_failure_or_skip_rejects_otherwise_green_execution(self):
        for key, failure_kind in (
            ("failedTests", "test_failure"),
            ("skippedTests", "unexpected_skip"),
        ):
            with self.subTest(count=key), tempfile.TemporaryDirectory() as directory:
                tests, summary, _targets = ModulesNativeResultEvidenceTests().documents()
                summary["devicesAndConfigurations"][0][key] = 1
                evidence = Path(directory) / "evidence"
                runner, log = self.make_runner(evidence, tests, summary)

                with self.assertRaises(verification.GateFailure) as raised:
                    runner._execute_suite(
                        {"name": "Modules", "scheme": "Modules", "platform": "ios-simulator",
                         "testPlan": "ModulesNative"},
                        log,
                    )

                self.assertEqual(raised.exception.failure_kind, failure_kind)

    def test_malformed_destination_count_is_invalid_evidence(self):
        tests, summary, _targets = ModulesNativeResultEvidenceTests().documents()
        summary["devicesAndConfigurations"][0]["skippedTests"] = "0"
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory) / "evidence"
            runner, log = self.make_runner(evidence, tests, summary)

            with self.assertRaises(verification.GateFailure) as raised:
                runner._execute_suite(
                    {"name": "Modules", "scheme": "Modules", "platform": "ios-simulator",
                     "testPlan": "ModulesNative"},
                    log,
                )

            self.assertEqual(raised.exception.failure_kind, "evidence_invalid")

    def test_execution_rejects_native_destination_mismatch(self):
        tests, summary, _targets = ModulesNativeResultEvidenceTests().documents()
        tests["devices"][0]["deviceId"] = "different-simulator"
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory) / "evidence"
            runner, log = self.make_runner(evidence, tests, summary)

            with self.assertRaises(verification.GateFailure) as raised:
                runner._execute_suite(
                    {"name": "Modules", "scheme": "Modules", "platform": "ios-simulator",
                     "testPlan": "ModulesNative"},
                    log,
                )

            self.assertEqual(raised.exception.failure_kind, "evidence_invalid")

    def test_nonzero_xcodebuild_exit_rejects_otherwise_successful_results(self):
        tests, summary, _targets = ModulesNativeResultEvidenceTests().documents()
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory) / "evidence"
            runner, log = self.make_runner(evidence, tests, summary, exit_code=65)

            with self.assertRaises(verification.GateFailure) as raised:
                runner._execute_suite(
                    {"name": "Modules", "scheme": "Modules", "platform": "ios-simulator",
                     "testPlan": "ModulesNative"},
                    log,
                )

            self.assertEqual(raised.exception.exit_code, 65)
            self.assertEqual(runner.suite_records["Modules"]["commandExitCode"], 65)


class XCResultExportTests(unittest.TestCase):
    def test_export_launch_failure_is_logged_and_returns_no_structured_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory)
            bundle = evidence / "results/Modules.xcresult"
            bundle.mkdir(parents=True)
            log = evidence / "logs/execute_Modules.log"
            log.parent.mkdir()
            runner = verification.VerificationRunner.__new__(verification.VerificationRunner)
            runner.evidence = evidence

            with patch.object(
                verification.subprocess,
                "run",
                side_effect=FileNotFoundError("xcresulttool unavailable"),
            ):
                result = runner._export_xcresult(bundle, "tests", "Modules", log)

            self.assertIsNone(result)
            self.assertIn("xcresult export could not start", log.read_text(encoding="utf-8"))

    def test_export_failure_and_malformed_json_are_logged_and_not_exported(self):
        for label, kind, completed, expected_log in (
            ("failed export", "tests", Mock(returncode=65, stdout="partial output", stderr="export failed"), "export failed"),
            ("malformed tests JSON", "tests", Mock(returncode=0, stdout="{malformed", stderr=""), "{malformed"),
            ("malformed summary JSON", "summary", Mock(returncode=0, stdout="{malformed", stderr=""), "{malformed"),
        ):
            with self.subTest(case=label), tempfile.TemporaryDirectory() as directory:
                evidence = Path(directory)
                bundle = evidence / "results/Modules.xcresult"
                bundle.mkdir(parents=True)
                log = evidence / "logs/execute_Modules.log"
                log.parent.mkdir()
                runner = verification.VerificationRunner.__new__(verification.VerificationRunner)
                runner.evidence = evidence
                destination = evidence / "results" / f"Modules-{kind}.json"
                destination.write_text('{"totalTestCount": 2}', encoding="utf-8")

                with patch.object(verification.subprocess, "run", return_value=completed):
                    result = runner._export_xcresult(bundle, kind, "Modules", log)

                self.assertIsNone(result)
                self.assertIn(expected_log, log.read_text(encoding="utf-8"))
                self.assertFalse(destination.exists())

    def test_missing_bundle_clears_stale_export(self):
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory)
            results = evidence / "results"
            results.mkdir()
            destination = results / "Modules-tests.json"
            destination.write_text('{"testNodes": []}', encoding="utf-8")
            log = evidence / "logs/execute_Modules.log"
            log.parent.mkdir()
            runner = verification.VerificationRunner.__new__(verification.VerificationRunner)
            runner.evidence = evidence

            result = runner._export_xcresult(results / "Modules.xcresult", "tests", "Modules", log)

            self.assertIsNone(result)
            self.assertFalse(destination.exists())


class MacSuiteIsolationTests(unittest.TestCase):
    def test_database_aggregate_requires_terminal_success_and_no_skips(self):
        passed = "Test Suite 'All tests' passed at 12:00\n"
        summary = "Executed 12 tests, with 0 failures (0 unexpected) in 1 second\n"
        for text in (
            "", summary, passed + summary.replace("12", "0"),
            passed + summary.replace("0 failures", "1 failure"),
            passed + summary.replace("with ", "with 1 test skipped and "),
            "Test Case 'example' skipped\n" + passed + summary,
            passed + summary + "interrupted",
        ):
            with self.subTest(text=text), self.assertRaises(verification.GateFailure):
                verification._require_native_success("DatabasePipelineTests", 0, text, verification._database_result(text))

    def test_only_built_database_bundle_runs_under_network_denial(self):
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory) / "evidence"
            evidence.mkdir()
            runner = verification.VerificationRunner.__new__(verification.VerificationRunner)
            runner.evidence = evidence
            runner.derived_data = Path(directory) / "DerivedData"
            runner.work = Path(directory) / "work"
            runner.candidate = Path(directory) / "candidate/Pokedex.sqlite"
            runner.provenance = {}
            runner.suite_records = {"DatabasePipelineTests": {}}
            runner._xcode_build_args = lambda scheme, destination, action: [
                "/usr/bin/xcodebuild", action
            ]
            calls = []
            environments = []
            packaged_checks = []

            runner._require_process = lambda args, log: calls.append(args)
            runner._verify_packaged_candidate = lambda *args, **kwargs: packaged_checks.append(args)
            runner._write_manifest = lambda: None
            suite = {
                "name": "DatabasePipelineTests",
                "scheme": "DatabasePipelineTests",
                "targetName": "DatabasePipelineTests",
                "targetIdentifier": "test-target",
                "platform": "macos",
            }
            runner._build_for_testing(suite, evidence / "build-for-testing.log")
            self.assertEqual(packaged_checks[0][1], "macos")

            bundle = runner.derived_data / "Build/Products/Debug/DatabasePipelineTests.xctest"
            bundle.mkdir(parents=True)
            xctest_log = (
                "Test Suite 'All tests' passed at 12:00\n"
                "Executed 1 test, with 0 failures (0 unexpected) in 0.001 (0.002) seconds\n"
            )

            def run_isolated_xctest(args, log, env=None):
                calls.append(args)
                environments.append(env)
                log.parent.mkdir(parents=True, exist_ok=True)
                log.write_text(xctest_log, encoding="utf-8")
                return 0

            runner._run_process = run_isolated_xctest
            runner._execute_suite(suite, evidence / "execution.log")

            self.assertEqual(calls, [
                ["/usr/bin/xcodebuild", "build-for-testing"],
                [str(verification.NETWORK_DENIED_XCTEST_RUNNER), str(bundle)],
            ])
            self.assertEqual(
                environments[0]["LLVM_PROFILE_FILE"],
                str(runner.work / "Profiles" / "DatabasePipelineTests-%p.profraw"),
            )
            result = runner.suite_records["DatabasePipelineTests"]["resultVerification"]
            self.assertEqual(result["totalTestCount"], 1)


class FailureClassificationTests(unittest.TestCase):
    def test_invalid_suite_registry_uses_no_hardcoded_suite_inventory(self):
        with patch.object(
            verification,
            "_load_config",
            side_effect=verification.VerificationError("invalid canonical suite registry"),
        ):
            runner = verification.VerificationRunner()

        self.assertEqual(runner.configuration_error, "invalid canonical suite registry")
        self.assertEqual(runner.configuration, {"requiredSuites": [], "suites": []})
        self.assertIn("preflight", runner.gate_names)
        self.assertFalse(any(name.startswith("execute_") for name in runner.gate_names))

        with patch.object(runner, "_validate_root"):
            with self.assertRaises(verification.GateFailure) as failure:
                runner._preflight(Path("/private/tmp/unused-release-verification.log"))
        self.assertEqual(failure.exception.failure_kind, "suite_configuration")

    def test_initialization_failure_does_not_write_through_an_unowned_evidence_root(self):
        with tempfile.TemporaryDirectory(prefix="pokedex-release-unowned-root-") as directory:
            root = Path(directory) / "verification"
            evidence = root / "evidence"
            evidence.mkdir(parents=True)
            retained = evidence / "manifest.json"
            retained.write_text("preserve existing evidence\n", encoding="utf-8")

            runner = verification.VerificationRunner.__new__(verification.VerificationRunner)
            runner.root_input = root
            runner.root = root
            runner.root_marker = root / ".pokedex-release-verification"
            runner.evidence = evidence
            runner.failure_reserve = root / "work" / ".failure-reserve"

            with patch.object(runner, "_initialize", side_effect=verification.VerificationError("init failed")):
                result = runner.run()

            self.assertEqual(result, 2)
            self.assertEqual(retained.read_text(encoding="utf-8"), "preserve existing evidence\n")

    def test_startup_disk_exhaustion_is_reported_with_disk_exit_status(self):
        runner = Mock()
        runner.run.side_effect = OSError(errno.ENOSPC, "No space left on device")
        error_output = io.StringIO()

        with patch.object(verification, "VerificationRunner", return_value=runner):
            with redirect_stderr(error_output):
                result = verification.main()

        self.assertEqual(result, errno.ENOSPC)
        self.assertIn("disk_exhaustion", error_output.getvalue())

    def test_failure_reserve_exhaustion_preserves_startup_evidence(self):
        with tempfile.TemporaryDirectory(
            prefix="pokedex-release-startup-enospc-", dir="/private/tmp"
        ) as temporary_root:
            with patch.dict(verification.os.environ, {"PIKADEX_RELEASE_BUILD_ROOT": temporary_root}):
                runner = verification.VerificationRunner()
                with (
                    patch.object(runner, "_resolve_simulator", return_value=None),
                    patch.object(
                        runner,
                        "_reserve_failure_space",
                        side_effect=OSError(errno.ENOSPC, "No space left on device"),
                    ),
                ):
                    try:
                        result = runner.run()
                    except OSError as error:
                        self.fail(f"startup disk exhaustion escaped evidence finalization: {error}")

            manifest_path = runner.evidence / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            preflight_log = (runner.evidence / "logs/preflight.log").read_text(encoding="utf-8")
            preflight_exit = (runner.evidence / "logs/preflight.exit").read_text(encoding="utf-8")
            completeness = json.loads(
                (runner.evidence / "evidence-completeness.json").read_text(encoding="utf-8")
            )

        self.assertEqual(result, errno.ENOSPC)
        self.assertEqual(manifest["runState"], "failed")
        self.assertEqual(manifest["firstFailure"]["gate"], "preflight")
        self.assertEqual(manifest["firstFailure"]["exitCode"], errno.ENOSPC)
        self.assertEqual(manifest["firstFailure"]["failureKind"], "disk_exhaustion")
        self.assertEqual(manifest["gates"]["preflight"]["status"], "failed")
        self.assertEqual(preflight_exit, f"{errno.ENOSPC}\n")
        self.assertIn("No space left on device", preflight_log)
        self.assertEqual(manifest["gates"]["crawler_provision"]["status"], "not_run")
        self.assertEqual(manifest["gates"]["source_database_integrity"]["status"], "passed")
        self.assertFalse(completeness["passed"])
        self.assertIn("toolchain.json", completeness["missingRequiredEvidence"])

    def test_preflight_disk_exhaustion_has_reserve_before_inventory_io(self):
        with tempfile.TemporaryDirectory(
            prefix="pokedex-release-preflight-enospc-", dir="/private/tmp"
        ) as temporary_root:
            with patch.dict(verification.os.environ, {"PIKADEX_RELEASE_BUILD_ROOT": temporary_root}):
                runner = verification.VerificationRunner()
                observed = {}

                def exhaust_during_inventory(_log):
                    observed["reserve_present"] = runner.failure_reserve.is_file()
                    raise OSError(errno.ENOSPC, "No space left on device")

                with patch.object(runner, "_resolve_simulator", side_effect=exhaust_during_inventory):
                    result = runner.run()

                manifest = json.loads((runner.evidence / "manifest.json").read_text(encoding="utf-8"))
                preflight_log = (runner.evidence / "logs/preflight.log").read_text(encoding="utf-8")
                reserve_remains = runner.failure_reserve.exists()

        self.assertEqual(result, errno.ENOSPC)
        self.assertTrue(observed["reserve_present"])
        self.assertFalse(reserve_remains)
        self.assertEqual(manifest["firstFailure"]["gate"], "preflight")
        self.assertEqual(manifest["firstFailure"]["failureKind"], "disk_exhaustion")
        self.assertIn("No space left on device", preflight_log)

    def test_terminal_manifest_uses_space_released_from_failure_reserve(self):
        with tempfile.TemporaryDirectory(
            prefix="pokedex-release-final-manifest-", dir="/private/tmp"
        ) as temporary_root:
            runner = verification.VerificationRunner.__new__(verification.VerificationRunner)
            runner.evidence = Path(temporary_root) / "evidence"
            runner.evidence.mkdir()
            runner.work = Path(temporary_root) / "work"
            runner.work.mkdir()
            runner.failure_reserve = runner.work / ".failure-reserve"
            runner.failure_reserve.write_bytes(b"reserved")
            runner.first_failure = None
            runner.manifest = {}
            runner.gates = {}
            runner.suite_records = {}

            original_write_manifest = runner._write_manifest

            def write_manifest_with_disk_pressure():
                if runner.manifest.get("finishedAt") and runner.failure_reserve.exists():
                    raise OSError(errno.ENOSPC, "No space left on device")
                original_write_manifest()

            with (
                patch.object(runner, "_initialize"),
                patch.object(runner, "_plan", return_value=[]),
                patch.object(runner, "_gate", return_value=True),
                patch.object(runner, "_write_manifest", side_effect=write_manifest_with_disk_pressure),
            ):
                try:
                    result = runner.run()
                except OSError as error:
                    self.fail(f"terminal manifest write used space still held in reserve: {error}")

            manifest = json.loads((runner.evidence / "manifest.json").read_text(encoding="utf-8"))

        self.assertEqual(result, 0)
        self.assertEqual(manifest["runState"], "passed")
        self.assertFalse(runner.failure_reserve.exists())

    def test_process_is_stopped_when_full_log_cannot_be_written(self):
        class FailOnProcessOutput:
            def __init__(self):
                self.writes = 0

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def write(self, _value):
                self.writes += 1
                if self.writes == 2:
                    raise OSError(errno.ENOSPC, "No space left on device")

            def flush(self):
                pass

        process = Mock()
        process.stdout = io.StringIO("build output\n")
        process.poll.return_value = None
        process.wait.return_value = 0
        log = FailOnProcessOutput()
        runner = verification.VerificationRunner.__new__(verification.VerificationRunner)

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(Path, "open", return_value=log):
                with patch.object(verification.subprocess, "Popen", return_value=process):
                    with self.assertRaises(OSError) as raised:
                        runner._run_process(["xcodebuild"], Path(directory) / "build.log")

        self.assertEqual(raised.exception.errno, errno.ENOSPC)
        process.terminate.assert_called_once()
        process.wait.assert_called_once()

    def test_failure_classification_distinguishes_disk_and_infrastructure(self):
        self.assertEqual(
            verification.classify_failure("xcodebuild: error: No space left on device"),
            "disk_exhaustion",
        )
        self.assertEqual(
            verification.classify_failure("Unable to find a destination matching the provided destination specifier"),
            "infrastructure_unavailable",
        )
        self.assertEqual(
            verification.classify_failure("Test Case failed: assertion did not hold"),
            "test_failure",
        )
        self.assertEqual(
            verification.classify_failure("pipeline operation timed out"),
            "gate_failure",
        )

    def test_simulator_boot_and_process_launch_failures_are_infrastructure(self):
        self.assertEqual(
            verification.classify_failure(
                "CoreSimulator: Failed to boot device with error attaching its disk image"
            ),
            "infrastructure_unavailable",
        )
        self.assertEqual(
            verification.classify_failure(
                "process launch failed: [Errno 2] No such file or directory: xcodebuild",
            ),
            "infrastructure_unavailable",
        )

    def test_disk_exhaustion_releases_reserved_space_and_finalizes_gate_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            evidence = root / "evidence"
            logs = evidence / "logs"
            logs.mkdir(parents=True)
            reserve = root / "work" / ".failure-reserve"
            reserve.parent.mkdir()
            reserve.write_bytes(b"reserved space")

            runner = verification.VerificationRunner.__new__(verification.VerificationRunner)
            runner.evidence = evidence
            runner.failure_reserve = reserve
            runner.gates = {"pokedex_build": {"status": "not_run"}}
            runner.first_failure = None
            runner._write_manifest = lambda: None

            def exhaust_disk(_log):
                raise OSError(errno.ENOSPC, "No space left on device")

            self.assertFalse(runner._gate("pokedex_build", exhaust_disk))

            self.assertFalse(reserve.exists())
            self.assertEqual(runner.gates["pokedex_build"]["failureKind"], "disk_exhaustion")
            self.assertEqual(runner.gates["pokedex_build"]["exitCode"], errno.ENOSPC)
            self.assertEqual(runner.first_failure["failureKind"], "disk_exhaustion")
            self.assertEqual((logs / "pokedex_build.exit").read_text(), f"{errno.ENOSPC}\n")
            self.assertIn("RUNNER ERROR: OSError", (logs / "pokedex_build.log").read_text())

    def test_network_probe_failure_is_reported_as_an_isolation_failure(self):
        runner = verification.VerificationRunner.__new__(verification.VerificationRunner)
        with tempfile.TemporaryDirectory() as directory:
            runner.evidence = Path(directory)
            runner.provenance = {}
            with patch.object(runner, "_run_process", return_value=4):
                with self.assertRaises(verification.GateFailure) as raised:
                    runner._network_probe(Path(directory) / "network.log")
        self.assertEqual(raised.exception.failure_kind, "network_isolation_failure")


class CrawlerProvisioningTests(unittest.TestCase):
    def test_sparse_checkout_roots_include_only_pinned_crawler_inputs(self):
        roots = verification.reviewed_input_sparse_roots(
            [
                {"path": "Crawlers/Data/Abilities.json"},
                {"path": "Research/AbilitiesGeneration9.json"},
            ]
        )
        self.assertEqual(roots, ["Data"])

    def test_sparse_checkout_rejects_paths_that_escape_the_pinned_checkout(self):
        with self.assertRaises(verification.VerificationError):
            verification.reviewed_input_sparse_roots([{"path": "Research/../outside.tsv"}])


class CandidateDatabaseBindingTests(unittest.TestCase):
    def test_candidate_must_keep_the_hash_recorded_by_offline_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            candidate = Path(directory) / "Pokedex.sqlite"
            candidate.write_bytes(b"validated candidate")
            runner = verification.VerificationRunner.__new__(verification.VerificationRunner)
            runner.candidate = candidate
            runner.provenance = {
                "candidateDatabase": {"sha256": verification.sha256_file(candidate)}
            }

            self.assertEqual(
                runner._require_validated_candidate_hash(),
                verification.sha256_file(candidate),
            )
            candidate.write_bytes(b"different candidate")
            with self.assertRaises(verification.GateFailure) as raised:
                runner._require_validated_candidate_hash()
            self.assertEqual(raised.exception.failure_kind, "candidate_binding")

    def test_matching_framework_resource_inside_app_bundle_is_verified(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            candidate = root / "candidate/Pokedex.sqlite"
            candidate.parent.mkdir()
            candidate.write_bytes(b"validated candidate")
            product = (
                root
                / "DerivedData/Build/Products/Debug-iphonesimulator/PikaDex.app/Frameworks"
                / "PokedexCore.framework/Pokedex.sqlite"
            )
            product.parent.mkdir(parents=True)
            product.write_bytes(candidate.read_bytes())
            native = product.with_name("PokemonReference.sqlite")
            native.write_bytes(b"validated native catalog")
            descriptor = product.with_name("CatalogPair.json")
            generation_id = "verified-generation"
            input_identity = "1" * 64
            descriptor.write_text(
                json.dumps(
                    {
                        "format": "PokedexCatalogPair",
                        "schemaVersion": 1,
                        "generationID": generation_id,
                        "inputIdentity": input_identity,
                        "artifacts": {
                            "legacy": {
                                "fileName": "Pokedex.sqlite",
                                "format": "CoreData",
                                "sha256": verification.sha256_file(product),
                                "bytes": product.stat().st_size,
                                "generationID": generation_id,
                            },
                            "native": {
                                "fileName": "PokemonReference.sqlite",
                                "format": "PokemonReference",
                                "schemaVersion": 3,
                                "scope": "pokemon",
                                "sha256": verification.sha256_file(native),
                                "bytes": native.stat().st_size,
                                "generationID": generation_id,
                            },
                        },
                    },
                    sort_keys=True,
                ),
                encoding="utf-8",
            )
            evidence = root / "evidence"
            evidence.mkdir()
            runner = verification.VerificationRunner.__new__(verification.VerificationRunner)
            runner.candidate = candidate
            runner.derived_data = root / "DerivedData"
            runner.evidence = evidence
            runner._reference_artifacts = lambda: {
                "pair": {
                    "generationID": "verified-generation",
                    "legacySha256": verification.sha256_file(candidate),
                    "nativeSha256": verification.sha256_file(native),
                    "descriptorSha256": verification.sha256_file(descriptor),
                }
            }
            validated_pair = runner._reference_artifacts()
            runner._reference_artifacts = lambda: validated_pair
            runner.provenance = {
                "candidateDatabase": {"sha256": verification.sha256_file(candidate)},
                "packagedCatalogs": [],
            }

            app = product.parents[2]
            for name in ("PokedexWidgetExtension", "TeamIntentHandler"):
                extension = app / "PlugIns" / f"{name}.appex"
                extension.mkdir(parents=True)
                (extension / name).touch()
            commands = Mock(returncode=0, stdout=(
                "name @rpath/PokedexCore.framework/PokedexCore (offset 24)\n"
                "path @executable_path/../../Frameworks (offset 12)"
            ))

            def verify_package():
                runner._verify_packaged_candidate(
                    evidence / "build.log", "ios-simulator", require_app_bundle=True
                )

            with patch.object(verification.subprocess, "run", return_value=commands):
                hashed_paths = []
                original_hash = verification.sha256_file

                def record_hash(path):
                    hashed_paths.append(Path(path))
                    return original_hash(path)

                with patch.object(verification, "sha256_file", side_effect=record_hash):
                    verify_package()
                self.assertEqual(
                    [hashed_paths.count(product.with_name(name)) for name in (
                        "Pokedex.sqlite", "PokemonReference.sqlite", "CatalogPair.json"
                    )],
                    [1, 1, 1],
                )
                self.assertEqual(len(runner.provenance["packagedExtensions"]), 2)

                standalone = root / "DerivedData/Build/Products/Debug-iphonesimulator/PokedexCore.framework"
                standalone.mkdir(parents=True)
                for name in ("Pokedex.sqlite", "PokemonReference.sqlite", "CatalogPair.json"):
                    app_resource = product.with_name(name)
                    standalone_resource = standalone / name
                    standalone_resource.write_bytes(app_resource.read_bytes())
                    original_bytes = app_resource.read_bytes()
                    app_resource.unlink()
                    with self.subTest(missing_app_resource=name):
                        with self.assertRaises(verification.GateFailure):
                            verify_package()
                    app_resource.write_bytes(original_bytes)

                for name in ("CatalogPair.json", "Pokedex.sqlite", "PokemonReference.sqlite"):
                    app_resource = product.with_name(name)
                    original_bytes = app_resource.read_bytes()
                    app_resource.write_bytes(original_bytes + b"changed")
                    with self.subTest(changed_app_resource=name):
                        with self.assertRaises(verification.GateFailure) as raised:
                            verify_package()
                        self.assertEqual(raised.exception.failure_kind, "candidate_binding")
                        self.assertIn(
                            str(app_resource.relative_to(runner.derived_data)), str(raised.exception)
                        )
                    app_resource.write_bytes(original_bytes)

                aliased = product.with_name("PokemonReference.sqlite")
                original_native = aliased.read_bytes()
                aliased.unlink()
                aliased.symlink_to(standalone / "PokemonReference.sqlite")
                with self.assertRaisesRegex(verification.GateFailure, "regular PokedexCore"):
                    verify_package()
                aliased.unlink()
                aliased.write_bytes(original_native)

                shadow = extension / "PokedexCore.framework"
                shadow.mkdir()
                with self.assertRaisesRegex(verification.GateFailure, "duplicate catalog"):
                    verify_package()
                shadow.rmdir()
                duplicate = extension / "Pokedex.sqlite"
                duplicate.touch()
                with self.assertRaisesRegex(verification.GateFailure, "Unexpected app catalog resource"):
                    verify_package()
                duplicate.unlink()
                with patch.object(commands, "stdout", ""):
                    with self.assertRaisesRegex(verification.GateFailure, "linkage"):
                        verify_package()
                product.write_bytes(b"another catalog")
                with self.assertRaises(verification.GateFailure):
                    verify_package()
                product.unlink()
                with self.assertRaises(verification.GateFailure):
                    verify_package()

            record = runner.provenance["packagedCatalogs"][0]
            self.assertTrue(record["matchesCandidate"])
            self.assertIn("ios-simulator", record["verifiedFor"])

    def test_bundled_native_catalog_is_rejected_by_name_by_path_and_by_content(self):
        with tempfile.TemporaryDirectory() as directory:
            bundle = Path(directory) / "Pokedex.app"
            legacy = bundle / "Frameworks/PokedexCore.framework/Pokedex.sqlite"
            legacy.parent.mkdir(parents=True)
            legacy.write_bytes(b"verified complete catalog")
            for name in ("PokemonReference.sqlite", "Pokedex.sqlite", "renamed.resource", "Pokedex.sqlite-wal"):
                with self.subTest(name=name):
                    extra = bundle / name
                    extra.write_bytes(b"SQLite format 3\0" + bytes(100))
                    with self.assertRaises(verification.GateFailure):
                        verification.VerificationRunner._inspect_app_catalog_resources(bundle)
                    extra.unlink()

    def test_versioned_macos_framework_resource_is_verified(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            candidate = root / "candidate/Pokedex.sqlite"
            candidate.parent.mkdir()
            candidate.write_bytes(b"validated candidate")
            product = (
                root
                / "DerivedData/Build/Products/Debug/PokedexCore.framework/Versions/A/Resources"
                / "Pokedex.sqlite"
            )
            product.parent.mkdir(parents=True)
            product.write_bytes(candidate.read_bytes())
            native = product.with_name("PokemonReference.sqlite")
            native.write_bytes(b"validated native catalog")
            descriptor = product.with_name("CatalogPair.json")
            descriptor.write_bytes(b"validated pair descriptor")
            evidence = root / "evidence"
            evidence.mkdir()
            runner = verification.VerificationRunner.__new__(verification.VerificationRunner)
            runner.candidate = candidate
            runner.derived_data = root / "DerivedData"
            runner.evidence = evidence
            runner._reference_artifacts = lambda: {
                "pair": {
                    "generationID": "verified-generation",
                    "legacySha256": verification.sha256_file(candidate),
                    "nativeSha256": verification.sha256_file(native),
                    "descriptorSha256": verification.sha256_file(descriptor),
                }
            }
            runner.provenance = {
                "candidateDatabase": {"sha256": verification.sha256_file(candidate)},
                "packagedCatalogs": [],
            }

            runner._verify_packaged_candidate(evidence / "build.log", "macos")

            record = runner.provenance["packagedCatalogs"][0]
            self.assertTrue(record["matchesCandidate"])
            self.assertIn("macos", record["verifiedFor"])


class SuiteConfigurationTests(unittest.TestCase):
    def test_suite_registry_matches_approved_digest(self):
        registry_path = Path(__file__).resolve().parents[1] / "release-verification-suites.json"
        actual_digest = hashlib.sha256(registry_path.read_bytes()).hexdigest()

        self.assertEqual(
            actual_digest,
            "e0d4599fac4ef66b2d02dd5bf1efb988653ecd3fdd62cc6d0c2fe7d68493ed68",
        )

    def test_canonical_registry_requires_every_suite_and_all_target_memberships(self):
        config = verification._load_config()
        suites = config["suites"]
        self.assertEqual(set(config["requiredSuites"]), {suite["name"] for suite in suites})
        self.assertEqual(len(config["requiredSuites"]), len(suites))
        for suite in suites:
            selection = verification.verify_scheme_and_target_membership(verification.REPOSITORY_ROOT, suite)
            if suite["platform"] == "ios-simulator":
                self.assertEqual(selection["testPlan"], suite["scheme"] + "Native")
            targets = selection["targets"]
            self.assertEqual(
                len(targets),
                1 + len(suite.get("additionalTargets", [])),
                suite["name"],
            )

    def test_configuration_cannot_drop_a_suite_from_its_canonical_inventory(self):
        config = verification._load_config()
        config["requiredSuites"] = config["requiredSuites"][:-1]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "suites.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            with self.assertRaisesRegex(verification.VerificationError, "canonical registry"):
                verification._load_config(path)

    def test_registry_rejects_legacy_ui_selection(self):
        config = verification._load_config()
        self.assertEqual(config["requiredSuites"], [
            "Modules", "PokedexTests", "PokedexConcurrencyTests", "DatabasePipelineTests",
        ])
        config["requiredSuites"].append("UserJourneyUITests")
        config["suites"].append({
            "name": "UserJourneyUITests", "scheme": "UserJourneyUITests",
            "targetName": "PokedexUITests", "targetIdentifier": "retired",
            "sourceGlobs": ["retired/*.swift"], "platform": "ios-simulator",
        })
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "suites.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            with self.assertRaisesRegex(verification.VerificationError, "Unsupported suite selection"):
                verification._load_config(path)


class CoexistenceReportTests(unittest.TestCase):
    def setUp(self):
        baseline = verification.load_baseline(verification.REFERENCE_BASELINE)
        moves = verification.load_move_baseline(
            verification.companion_path(verification.REFERENCE_BASELINE), baseline
        )
        self.coexistence = verification.load_coexistence_baseline(
            verification.coexistence_companion_path(verification.REFERENCE_BASELINE),
            baseline,
            moves,
        )
        manifest = self.coexistence["manifest"]
        metrics = manifest["metrics"]
        entries = [
            entry
            for entry in self.coexistence["findings"]["entries"]
            if entry["scope"] == "projected"
        ]
        findings = {
            "scope": "projected",
            "expectedOccurrences": sum(entry["occurrences"] for entry in entries),
            "observedOccurrences": sum(entry["occurrences"] for entry in entries),
            "changes": [],
            "observedEntries": entries,
        }
        self.report = {
            "catalogCoexistence": {
                "scope": ",".join(self.coexistence["definition"]["families"]),
                "projectionVersion": manifest["projectionVersion"],
                "baselineManifestSHA256": verification.FROZEN_CATALOG_COEXISTENCE_MANIFEST,
                "expected": metrics,
                "legacy": {"projection": metrics, "differences": []},
                "native": {"projection": metrics, "differences": []},
                "findings": {"legacy": findings, "native": findings},
            }
        }
        self.legacy_sha = "a" * 64
        self.native_sha = "b" * 64
        typed_reads = {
            field: None for field in verification.COEXISTENCE_TYPED_READBACK_FIELDS
        }
        typed_reads["game"] = "moon"
        self.report["catalogCoexistence"].update(
            typedReads=typed_reads,
            typedReadBinding={
                "legacySHA256": self.legacy_sha,
                "nativeSHA256": self.native_sha,
                "valuesSHA256": hashlib.sha256(verification.reference_json_bytes(typed_reads)).hexdigest(),
            },
        )

    def test_both_coexistence_sides_must_match_frozen_rows_relationships_and_findings(self):
        verification.VerificationRunner._require_coexistence_report(
            self.report, self.coexistence, self.legacy_sha, self.native_sha
        )

        mutated = json.loads(json.dumps(self.report))
        mutated["catalogCoexistence"]["native"]["projection"]["total"]["records"]["count"] += 1
        with self.assertRaisesRegex(verification.GateFailure, "projection"):
            verification.VerificationRunner._require_coexistence_report(
                mutated, self.coexistence, self.legacy_sha, self.native_sha
            )

        mutated = json.loads(json.dumps(self.report))
        mutated["catalogCoexistence"]["findings"]["legacy"]["observedEntries"].pop()
        with self.assertRaisesRegex(verification.GateFailure, "findings"):
            verification.VerificationRunner._require_coexistence_report(
                mutated, self.coexistence, self.legacy_sha, self.native_sha
            )

    def test_coexistence_typed_readback_rejects_unbound_values(self):
        mutated = json.loads(json.dumps(self.report))
        mutated["catalogCoexistence"]["typedReads"]["representative"] = "changed"

        with self.assertRaisesRegex(verification.GateFailure, "typed"):
            verification.VerificationRunner._require_coexistence_report(
                mutated, self.coexistence, self.legacy_sha, self.native_sha
            )

        mutated = json.loads(json.dumps(self.report))
        mutated["catalogCoexistence"]["typedReadBinding"]["nativeSHA256"] = "c" * 64
        with self.assertRaisesRegex(verification.GateFailure, "typed"):
            verification.VerificationRunner._require_coexistence_report(
                mutated, self.coexistence, self.legacy_sha, self.native_sha
            )

        mutated = json.loads(json.dumps(self.report))
        mutated["catalogCoexistence"]["typedReads"].pop("bagDetailsForBerryItem")
        mutated["catalogCoexistence"]["typedReadBinding"]["valuesSHA256"] = hashlib.sha256(
            verification.reference_json_bytes(mutated["catalogCoexistence"]["typedReads"])
        ).hexdigest()
        with self.assertRaisesRegex(verification.GateFailure, "typed"):
            verification.VerificationRunner._require_coexistence_report(
                mutated, self.coexistence, self.legacy_sha, self.native_sha
            )


class ArtifactScopeTests(unittest.TestCase):
    module_target_names = (
        "PokedexUIComponentTests",
        "DesignSystemTests",
        "PokedexCoreTests",
        "PokedexFeaturesTests",
        "PokedexRenderingTests",
    )

    @classmethod
    def module_targets(cls):
        return [{"targetName": name} for name in cls.module_target_names]

    @classmethod
    def module_suite_record(cls):
        return {
            "executionStarted": True,
            "commandExitCode": 0,
            "testPlan": "ModulesNative",
            "testPlanConfiguration": "Debug",
            "targets": cls.module_targets(),
        }

    @staticmethod
    def module_simulator_info():
        return {
            "identifier": "simulator-id",
            "name": "iPhone 17",
            "runtime": "com.apple.CoreSimulator.SimRuntime.iOS-27-0",
        }

    @classmethod
    def module_documents(cls):
        tests = {
            "devices": [{
                "deviceId": "simulator-id",
                "deviceName": "iPhone 17",
                "platform": "iOS Simulator",
                "osVersion": "27.0",
                "osBuildNumber": "24A434",
            }],
            "testPlanConfigurations": [{
                "configurationId": "1",
                "configurationName": "Debug",
            }],
            "testNodes": [
                {
                    "nodeType": "Test Plan",
                    "name": "ModulesNative",
                    "result": "Passed",
                    "children": [
                        {
                            "nodeType": "Unit test bundle",
                            "name": f"{name}.xctest",
                            "result": "Passed",
                            "children": [
                                {
                                    "nodeType": "Test Suite",
                                    "name": f"{name} suite",
                                    "result": "Passed",
                                    "children": [
                                        {"nodeType": "Test Case", "name": "testOne", "result": "Passed"}
                                    ],
                                }
                            ],
                        }
                        for name in cls.module_target_names
                    ],
                }
            ]
        }
        summary = {
            "result": "Passed",
            "totalTestCount": len(cls.module_target_names),
            "passedTests": len(cls.module_target_names),
            "failedTests": 0,
            "skippedTests": 0,
            "devicesAndConfigurations": [{
                "device": {
                    "deviceId": "simulator-id",
                    "deviceName": "iPhone 17",
                    "platform": "iOS Simulator",
                    "osVersion": "27.0",
                    "osBuildNumber": "24A434",
                },
                "testPlanConfiguration": {
                    "configurationId": "1",
                    "configurationName": "Debug",
                },
            }],
        }
        return tests, summary

    @classmethod
    def write_module_result_artifacts(cls, evidence):
        results = evidence / "results"
        results.mkdir(parents=True, exist_ok=True)
        (results / "Modules.xcresult").mkdir(exist_ok=True)
        (results / "Modules.xcresult/Info.plist").write_text("fixture")
        tests, summary = cls.module_documents()
        (results / "Modules-tests.json").write_text(json.dumps(tests), encoding="utf-8")
        (results / "Modules-summary.json").write_text(json.dumps(summary), encoding="utf-8")
        native = verification._native_result_evidence(
            tests,
            summary,
            cls.module_targets(),
            verification._native_expected_context(
                cls.module_suite_record(), cls.module_simulator_info()
            ),
        )
        native["semanticEvidenceSha256"] = {
            kind: verification.sha256_file(results / f"Modules-{kind}.json")
            for kind in ("tests", "summary")
        }
        return native

    def test_pipeline_report_collection_excludes_normalized_sources_and_database(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runner = verification.VerificationRunner.__new__(verification.VerificationRunner)
            runner.pipeline_output = root / "output"
            runner.evidence = root / "evidence"
            reports = runner.pipeline_output / "reports"
            reports.mkdir(parents=True)
            for name in ("preflight.json", "preflight.txt", "validation.json", "validation.txt"):
                (reports / name).write_text(name, encoding="utf-8")
            normalized = runner.pipeline_output / "normalized-inputs" / "Data.json"
            normalized.parent.mkdir()
            normalized.write_text("source copy", encoding="utf-8")
            candidate = runner.pipeline_output / "candidate" / "Pokedex.sqlite"
            candidate.parent.mkdir()
            candidate.write_bytes(b"database")

            copied = runner._collect_pipeline_reports()

            self.assertEqual(len(copied), 4)
            self.assertTrue(all((runner.evidence / item).is_file() for item in copied))
            self.assertFalse((runner.evidence / "reports/pipeline/Data.json").exists())
            self.assertFalse((runner.evidence / "reports/pipeline/Pokedex.sqlite").exists())

    def test_passed_simulator_suite_requires_all_structured_xcresult_artifacts(self):
        required_artifacts = (
            "results/Modules.xcresult",
            "results/Modules-tests.json",
            "results/Modules-summary.json",
        )
        for missing_artifact in required_artifacts:
            with self.subTest(missing=missing_artifact), tempfile.TemporaryDirectory() as directory:
                evidence = Path(directory)
                runner = verification.VerificationRunner.__new__(verification.VerificationRunner)
                runner.evidence = evidence
                runner.configuration = {"suites": [{
                    "name": "Modules", "platform": "ios-simulator", "testPlan": "ModulesNative"
                }]}
                runner.gate_names = ["execute_Modules"]
                runner.gates = {
                    "execute_Modules": {"status": "passed"},
                }
                runner.simulator_info = self.module_simulator_info()
                runner.suite_records = {"Modules": self.module_suite_record()}
                for name in ("manifest.json", "provenance.json", "toolchain.json"):
                    (evidence / name).write_text("{}", encoding="utf-8")
                for name in runner.gate_names:
                    path = evidence / "logs" / f"{name}.log"
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text("", encoding="utf-8")
                    path.with_suffix(".exit").write_text("0\n", encoding="utf-8")
                runner.suite_records["Modules"]["resultVerification"] = self.write_module_result_artifacts(evidence)
                runner.suite_records["Modules"]["semanticEvidenceSha256"] = runner.suite_records["Modules"]["resultVerification"].pop("semanticEvidenceSha256")
                runner.suite_records["Modules"].update(executionStarted=True, commandState="terminal", commandExitCode=0)
                target = evidence / missing_artifact
                if target.is_dir():
                    (target / "Info.plist").unlink()
                    target.rmdir()
                else:
                    target.unlink()

                with self.assertRaises(verification.GateFailure) as raised:
                    runner._evidence_completeness(evidence / "completeness.log")

                report = json.loads((evidence / "evidence-completeness.json").read_text())
                self.assertEqual(raised.exception.failure_kind, "incomplete")
                self.assertFalse(report["passed"])
                self.assertIn(missing_artifact, report["missingRequiredEvidence"])

    def test_complete_reconciled_simulator_evidence_passes_finalization(self):
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory)
            runner = verification.VerificationRunner.__new__(verification.VerificationRunner)
            runner.evidence = evidence
            runner.configuration = {"suites": [{
                "name": "Modules", "platform": "ios-simulator", "testPlan": "ModulesNative"
            }]}
            runner.gate_names = ["execute_Modules"]
            runner.gates = {
                "execute_Modules": {"status": "passed"},
            }
            runner.simulator_info = self.module_simulator_info()
            runner.suite_records = {"Modules": self.module_suite_record()}
            for name in ("manifest.json", "provenance.json", "toolchain.json"):
                (evidence / name).write_text("{}", encoding="utf-8")
            for name in runner.gate_names:
                path = evidence / "logs" / f"{name}.log"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("", encoding="utf-8")
                path.with_suffix(".exit").write_text("0\n", encoding="utf-8")
            runner.suite_records["Modules"]["resultVerification"] = self.write_module_result_artifacts(evidence)
            runner.suite_records["Modules"]["semanticEvidenceSha256"] = runner.suite_records["Modules"]["resultVerification"].pop("semanticEvidenceSha256")
            runner.suite_records["Modules"].update(executionStarted=True, commandState="terminal", commandExitCode=0)

            runner._evidence_completeness(evidence / "completeness.log")

            report = json.loads((evidence / "evidence-completeness.json").read_text())
            self.assertTrue(report["passed"], report)
            tests_path = evidence / "results/Modules-tests.json"
            tests = json.loads(tests_path.read_text())
            tests_path.write_text(json.dumps(tests, indent=2), encoding="utf-8")
            _missing, invalid = runner._validate_simulator_xcresult_artifacts("Modules")
            self.assertTrue(any("changed semantic export" in item for item in invalid), invalid)

    def test_database_finalization_checks_transcript_bytes_without_reparsing(self):
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory)
            name = "DatabasePipelineTests"
            runner = verification.VerificationRunner.__new__(verification.VerificationRunner)
            runner.evidence = evidence
            runner.configuration = {"suites": [{"name": name, "platform": "macos"}]}
            runner.gate_names = [f"execute_{name}"]
            runner.gates = {f"execute_{name}": {"status": "passed"}}
            transcript = evidence / "logs" / f"{name}-xctest.log"
            transcript.parent.mkdir(parents=True)
            transcript.write_text("terminal XCTest aggregate\n", encoding="utf-8")
            runner.suite_records = {name: {
                "executionStarted": True,
                "commandState": "terminal",
                "commandExitCode": 0,
                "semanticEvidenceSha256": verification.sha256_file(transcript),
                "resultVerification": {"valid": True},
            }}
            for artifact in ("manifest.json", "provenance.json", "toolchain.json"):
                (evidence / artifact).write_text("{}", encoding="utf-8")
            gate_log = evidence / "logs" / f"execute_{name}.log"
            gate_log.write_text("", encoding="utf-8")
            gate_log.with_suffix(".exit").write_text("0\n", encoding="utf-8")

            with patch.object(verification, "_database_result", side_effect=AssertionError("reparsed")):
                runner._evidence_completeness(evidence / "finalizer.log")
            self.assertTrue(json.loads((evidence / "evidence-completeness.json").read_text())["passed"])

            transcript.write_text("semantically same transcript with different bytes\n", encoding="utf-8")
            with patch.object(verification, "_database_result", side_effect=AssertionError("reparsed")):
                with self.assertRaises(verification.GateFailure):
                    runner._evidence_completeness(evidence / "finalizer.log")
            report = json.loads((evidence / "evidence-completeness.json").read_text())
            self.assertTrue(any("changed semantic transcript" in item for item in report["invalidRequiredEvidence"]))

    def test_passed_suite_requires_recorded_valid_semantic_verdict(self):
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory)
            runner = verification.VerificationRunner.__new__(verification.VerificationRunner)
            runner.evidence = evidence
            runner.configuration = {"suites": [{"name": "Modules", "platform": "ios-simulator"}]}
            runner.gate_names = ["execute_Modules"]
            runner.gates = {"execute_Modules": {"status": "passed"}}
            runner.simulator_info = self.module_simulator_info()
            runner.suite_records = {"Modules": {
                "executionStarted": True, "commandState": "terminal", "commandExitCode": 0,
                "resultVerification": {"valid": False},
            }}
            for name in ("manifest.json", "provenance.json", "toolchain.json"):
                (evidence / name).write_text("{}", encoding="utf-8")
            gate_log = evidence / "logs/execute_Modules.log"
            gate_log.parent.mkdir(parents=True)
            gate_log.write_text("", encoding="utf-8")
            gate_log.with_suffix(".exit").write_text("0\n", encoding="utf-8")

            with self.assertRaises(verification.GateFailure):
                runner._evidence_completeness(evidence / "finalizer.log")
            report = json.loads((evidence / "evidence-completeness.json").read_text())
            self.assertTrue(any("missing valid recorded semantic verdict" in item
                                for item in report["invalidRequiredEvidence"]))

    def test_started_suite_records_missing_results_without_overwriting_first_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory)
            runner = verification.VerificationRunner.__new__(verification.VerificationRunner)
            runner.evidence = evidence
            runner.configuration = {"suites": [{
                "name": "Modules", "platform": "ios-simulator", "testPlan": "ModulesNative"
            }]}
            runner.gate_names = ["execute_Modules", "evidence_completeness"]
            runner.gates = {
                "execute_Modules": {"status": "failed"},
                "evidence_completeness": {"status": "not_run", "exitCode": None, "failureKind": None},
            }
            runner.first_failure = {
                "gate": "execute_Modules",
                "exitCode": 65,
                "failureKind": "disk_exhaustion",
                "message": "No space left on device",
            }
            first_failure = runner.first_failure.copy()
            runner._write_manifest = lambda: None
            runner.suite_records = {"Modules": {"executionStarted": True}}
            for name in ("manifest.json", "provenance.json", "toolchain.json"):
                (evidence / name).write_text("{}", encoding="utf-8")
            for name in runner.gate_names:
                path = evidence / "logs" / f"{name}.log"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("", encoding="utf-8")
                path.with_suffix(".exit").write_text("1\n", encoding="utf-8")
            self.assertFalse(runner._gate("evidence_completeness", runner._evidence_completeness))
            report = json.loads((evidence / "evidence-completeness.json").read_text())
            self.assertEqual(runner.first_failure, first_failure)
            self.assertIn("results/Modules.xcresult", report["missingRequiredEvidence"])
            self.assertIn("results/Modules-tests.json", report["missingRequiredEvidence"])
            self.assertIn("results/Modules-summary.json", report["missingRequiredEvidence"])

    def test_accepted_cache_candidate_requires_fresh_validation_report(self):
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory)
            runner = verification.VerificationRunner.__new__(verification.VerificationRunner)
            runner.evidence = evidence
            runner.configuration = {"suites": []}
            runner.gate_names = ["catalog_verify"]
            runner.gates = {"catalog_verify": {"status": "passed"}}
            runner.provenance = {
                "pipelineReports": [
                    "preflight.json",
                    "preflight.txt",
                    "validation.json",
                    "validation.txt",
                ],
                "catalogCache": {"candidateValidation": {"status": "passed"}},
            }
            runner.suite_records = {}
            for name in ("manifest.json", "provenance.json", "toolchain.json"):
                (evidence / name).write_text("{}\n", encoding="utf-8")
            log = evidence / "logs/catalog_verify.log"
            log.parent.mkdir(parents=True)
            log.write_text("", encoding="utf-8")
            log.with_suffix(".exit").write_text("0\n", encoding="utf-8")
            pipeline_reports = evidence / "reports/pipeline"
            pipeline_reports.mkdir(parents=True)
            for name in runner.provenance["pipelineReports"]:
                (pipeline_reports / name).write_text("{}\n", encoding="utf-8")
            reference_reports = evidence / "reports/pokemon-reference"
            reference_reports.mkdir(parents=True)
            retained_hashes = {}
            for name in ("verification.json", "CatalogPair.json", "pair-validation.json"):
                path = reference_reports / name
                path.write_text("{}\n", encoding="utf-8")
                retained_hashes[name] = verification.sha256_file(path)
            runner.provenance["pokemonReference"] = {
                "retainedReport": "reports/pokemon-reference/verification.json",
                "retainedArtifacts": {
                    "report": "reports/pokemon-reference/verification.json",
                    "pairDescriptor": "reports/pokemon-reference/CatalogPair.json",
                    "pairValidation": "reports/pokemon-reference/pair-validation.json",
                },
                "artifacts": {
                    "report": {"sha256": retained_hashes["verification.json"]},
                    "pairDescriptor": {"sha256": retained_hashes["CatalogPair.json"]},
                    "pairValidation": {"sha256": retained_hashes["pair-validation.json"]},
                },
            }

            with self.assertRaises(verification.GateFailure) as raised:
                runner._evidence_completeness(evidence / "completeness.log")

            report = json.loads((evidence / "evidence-completeness.json").read_text())
            self.assertEqual(raised.exception.failure_kind, "incomplete")
            self.assertIn(
                "reports/pipeline/cache-candidate-validation.json",
                report["missingRequiredEvidence"],
            )


class RootSafetyTests(unittest.TestCase):
    def test_ownership_marker_symlink_is_rejected_without_following_it(self):
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory).resolve()
            root = parent / "verification"
            root.mkdir()
            outside = parent / "outside.txt"
            outside.write_text("preserve", encoding="utf-8")
            marker = root / ".pokedex-release-verification"
            marker.symlink_to(outside)
            runner = verification.VerificationRunner.__new__(verification.VerificationRunner)
            runner.root_input = root
            runner.root = root
            runner.root_marker = marker

            with self.assertRaisesRegex(verification.VerificationError, "symbolic link"):
                runner._validate_root()
            self.assertEqual(outside.read_text(encoding="utf-8"), "preserve")


class ModulesAdmissionTests(unittest.TestCase):
    def test_checker_reference_membership_and_integrity(self):
        digest = hashlib.sha256(b"reviewed").hexdigest()
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(verification, "ACTIVE_CHECKER_REFERENCES", {"active.png": digest}),
            patch.object(verification, "ARCHIVED_CHECKER_REFERENCES", {"old.txt": digest}),
        ):
            directory = Path(temp).resolve()
            active, old = directory / "active.png", directory / "old.txt"
            active.write_bytes(b"reviewed")
            old.write_bytes(b"reviewed")
            verification._check_checker_references(directory)
            for path in (active, old):
                with self.subTest(name=path.name):
                    path.write_bytes(b"changed")
                    with self.assertRaises(verification.VerificationError):
                        verification._check_checker_references(directory)
                    path.unlink()
                    with self.assertRaises(verification.VerificationError):
                        verification._check_checker_references(directory)
                    path.write_bytes(b"reviewed")
            extra = directory / "unapproved.png"
            extra.write_bytes(b"reviewed")
            with self.assertRaises(verification.VerificationError):
                verification._check_checker_references(directory)
            extra.unlink()
            old.unlink()
            old.symlink_to(active)
            with self.assertRaises(verification.VerificationError):
                verification._check_checker_references(directory)
            old.unlink()
            verification.os.link(active, old)
            with self.assertRaises(verification.VerificationError):
                verification._check_checker_references(directory)

    def test_inherited_modes_prevent_execution(self):
        runner = verification.VerificationRunner()
        for key in ("TEST_RUNNER_PIKADEX_CAPTURE_MODE", "PREFIRE_RENDER", "SNAPSHOT_TESTING_RECORD",
                    "PIKADEX_TEST_PROFILE", "PIKADEX_TEST_SIMULATOR"):
            with self.subTest(key=key), patch.dict(verification.os.environ, {key: "record"}):
                with self.assertRaisesRegex(verification.VerificationError, "Inherited test mode"):
                    runner._check_modules_inputs()


if __name__ == "__main__":
    unittest.main()
