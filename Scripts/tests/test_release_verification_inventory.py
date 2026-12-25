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


class TestIdentifierTests(unittest.TestCase):
    def test_normalizes_compiled_enumeration_and_xctest_log_identities(self):
        self.assertEqual(
            verification.normalize_test_identifier(
                "PokedexTests.xctest/DeepLinkTests/testTeamRouteConstructionAndParsing()"
            ),
            "DeepLinkTests/testTeamRouteConstructionAndParsing",
        )
        self.assertEqual(
            verification.normalize_test_identifier("-[DeepLinkTests testTeamRouteConstructionAndParsing]"),
            "DeepLinkTests/testTeamRouteConstructionAndParsing",
        )
        self.assertEqual(
            verification.normalize_test_identifier(
                "-[DatabasePipelineTests.PipelineCoordinatorTests testVerifyDoesNotNeedOrInstallAnExistingDatabase]"
            ),
            "PipelineCoordinatorTests/testVerifyDoesNotNeedOrInstallAnExistingDatabase",
        )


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

    def test_compiled_enumeration_json_provides_the_executable_inventory(self):
        document = {
            "testNodes": [
                {
                    "nodeType": "Test Suite",
                    "name": "DeepLinkTests",
                    "children": [
                        {
                            "nodeType": "Test Case",
                            "nodeIdentifier": "PokedexTests/DeepLinkTests/testValidRoute()",
                        }
                    ],
                }
            ]
        }

        self.assertEqual(
            verification.extract_enumerated_tests(document),
            ["DeepLinkTests/testValidRoute"],
        )

    def test_xcode_27_enumeration_values_provide_compiled_test_identities(self):
        document = {
            "errors": [],
            "values": [
                {
                    "kind": "plan",
                    "name": "Modules",
                    "children": [
                        {
                            "kind": "target",
                            "name": "PokedexCoreTests",
                            "children": [
                                {
                                    "kind": "class",
                                    "name": "GameTests",
                                    "children": [
                                        {"kind": "test", "name": "testStableIdentity()"}
                                    ],
                                }
                            ],
                        }
                    ],
                }
            ],
        }

        self.assertEqual(
            verification.extract_enumerated_tests(document),
            ["GameTests/testStableIdentity"],
        )

    def test_enumeration_errors_fail_closed_even_when_json_is_valid(self):
        with self.assertRaises(verification.VerificationError):
            verification.extract_enumerated_tests(
                {"errors": ["scheme failed to enumerate"], "values": []}
            )

    def test_unrecognized_enumeration_shape_fails_closed(self):
        with self.assertRaises(verification.VerificationError):
            verification.extract_enumerated_tests({"tests": []})

    def test_malformed_explicit_enumeration_identity_cannot_fall_back(self):
        malformed_fields = [
            ("nodeIdentifier", None, "testIdentifier"),
            ("nodeIdentifier", "", "testIdentifier"),
            ("nodeIdentifier", "   ", "testIdentifier"),
            ("nodeIdentifier", 42, "testIdentifier"),
            ("nodeIdentifier", [], "testIdentifier"),
            ("testIdentifier", None, "identifier"),
            ("identifier", None, None),
        ]
        for field, value, lower_priority_field in malformed_fields:
            test_case = {"kind": "test", "name": "testOne()", field: value}
            if lower_priority_field:
                test_case[lower_priority_field] = "ExampleTests/testOne()"
            document = {
                "nodeType": "Test Suite",
                "name": "ExampleTests",
                "children": [test_case],
            }
            with self.subTest(field=field, identity=value):
                with self.assertRaises(verification.VerificationError):
                    verification.extract_enumerated_tests(document)

    def test_compiled_enumeration_rejects_duplicate_identities(self):
        document = {
            "testNodes": [
                {"nodeType": "Test Case", "nodeIdentifier": "Target/ExampleTests/testCase()"},
                {"nodeType": "Test Case", "nodeIdentifier": "Target/ExampleTests/testCase()"},
            ]
        }
        report = verification.reconcile_source_and_enumeration(
            ["ExampleTests/testCase"], verification.extract_enumerated_tests(document)
        )
        self.assertFalse(report["passed"])
        self.assertEqual(report["duplicateCompiledIdentities"], ["ExampleTests/testCase"])


class MultiTargetMembershipTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="pokedex-target-inventory-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.suite = {
            "name": "ExampleModules", "scheme": "Modules", "targetName": "CoreTests",
            "targetIdentifier": "CORE", "sourceGlobs": ["Core/**/*.swift"],
            "additionalTargets": [{
                "targetName": "DesignTests", "targetIdentifier": "DESIGN",
                "sourceGlobs": ["Design/**/*.swift"],
            }],
        }
        self.objects = {}
        for identifier, folder, name in (("CORE", "Core", "CoreTests"), ("DESIGN", "Design", "DesignTests")):
            path = self.root / folder / "Tests.swift"
            path.parent.mkdir()
            path.write_text(f"final class {name}: XCTestCase {{ func testExample() {{}} }}", encoding="utf-8")
            self.objects.update({
                identifier: {"name": name, "buildPhases": [identifier + "PHASE"]},
                identifier + "PHASE": {"isa": "PBXSourcesBuildPhase", "files": [identifier + "BUILD"]},
                identifier + "BUILD": {"fileRef": identifier + "FILE"},
                identifier + "FILE": {"isa": "PBXFileReference", "path": f"{folder}/Tests.swift"},
            })
        self.members = [("CORE", "CoreTests", "NO"), ("DESIGN", "DesignTests", "NO")]
        self.addCleanup(patch.stopall)
        patch.object(verification, "SCHEME_ROOT", self.root).start()
        patch.object(verification, "_plist_json", return_value={"objects": self.objects}).start()

    def inventory(self):
        references = "".join(
            f'<TestableReference skipped="{skipped}"><BuildableReference '
            f'BlueprintIdentifier="{identifier}" BlueprintName="{name}"/></TestableReference>'
            for identifier, name, skipped in self.members
        )
        (self.root / "Modules.xcscheme").write_text(
            f"<Scheme><TestAction><Testables>{references}</Testables></TestAction></Scheme>", encoding="utf-8"
        )
        return verification.verify_scheme_and_target_membership(self.root, self.suite)

    def test_two_targets_retain_individual_inventories_and_suite_union(self):
        self.members.reverse()
        inventory = self.inventory()
        self.assertEqual(inventory["sourceTests"], ["CoreTests/testExample", "DesignTests/testExample"])
        self.assertEqual(inventory["sourceFiles"], ["Core/Tests.swift", "Design/Tests.swift"])
        self.assertEqual([target["targetIdentifier"] for target in inventory["targets"]], ["CORE", "DESIGN"])
        for target in inventory["targets"]:
            self.assertEqual(target["sourceFileCount"], 1)
            self.assertEqual(target["sourceDeclarationCount"], 1)
            self.assertEqual(target["unconditionalSourceDeclarationCount"], 1)
            self.assertEqual(target["conditionalSourceCandidateCount"], 0)
        compiled = inventory["sourceTests"]
        self.assertTrue(verification.reconcile_source_and_enumeration(compiled, compiled)["passed"])
        self.assertTrue(verification.reconcile_results(
            compiled, [{"identifier": test, "result": "passed"} for test in compiled], 2
        )["passed"])

    def test_missing_skipped_unexpected_and_duplicate_targets_fail_closed(self):
        members = self.members.copy()
        for invalid in (
            members[:1], members[1:],
            [members[0], ("DESIGN", "DesignTests", "YES")],
            members + [("EXTRA", "ExtraTests", "NO")],
            members + [members[1]],
            [members[0], ("OTHER", "DesignTests", "NO")],
            [members[0], ("DESIGN", "WrongTests", "NO")],
        ):
            with self.subTest(members=invalid):
                self.members = invalid
                with self.assertRaisesRegex(verification.VerificationError, "test membership"):
                    self.inventory()

    def test_each_target_requires_project_identity(self):
        self.objects["DESIGN"]["name"] = "WrongTests"
        with self.assertRaisesRegex(verification.VerificationError, "identity mismatch"):
            self.inventory()

    def test_each_target_requires_all_configured_sources_in_build_phase(self):
        for identifier in ("CORE", "DESIGN"):
            with self.subTest(target=identifier):
                phase = self.objects[identifier + "PHASE"]
                files = phase["files"]
                phase["files"] = []
                with self.assertRaisesRegex(verification.VerificationError, "missing from target membership"):
                    self.inventory()
                phase["files"] = files

    def test_each_target_requires_source_files(self):
        (self.root / "Design/Tests.swift").unlink()
        with self.assertRaisesRegex(verification.VerificationError, "No source files"):
            self.inventory()

    def test_each_target_requires_test_declarations(self):
        (self.root / "Design/Tests.swift").write_text("final class Helpers {}", encoding="utf-8")
        with self.assertRaisesRegex(verification.VerificationError, "No XCTest-style test declarations"):
            self.inventory()

    def test_normalized_identity_collisions_across_targets_fail_before_union(self):
        for source in (
            "final class CoreTests: XCTestCase { func testExample() {} }",
            "#if DEBUG\nfinal class CoreTests: XCTestCase { func testExample() {} }\n#endif",
        ):
            with self.subTest(source=source):
                (self.root / "Design/Tests.swift").write_text(source, encoding="utf-8")
                with self.assertRaisesRegex(verification.VerificationError, "Duplicate normalized test identity"):
                    self.inventory()

    def test_omitting_additional_target_from_compiled_enumeration_fails(self):
        inventory = self.inventory()
        report = verification.reconcile_source_and_enumeration(inventory["sourceTests"], ["CoreTests/testExample"])
        self.assertFalse(report["passed"])
        self.assertEqual(report["missingFromCompiledEnumeration"], ["DesignTests/testExample"])

    def test_omitting_additional_target_results_fails(self):
        compiled = self.inventory()["sourceTests"]
        report = verification.reconcile_results(
            compiled, [{"identifier": "CoreTests/testExample", "result": "passed"}], 1
        )
        self.assertFalse(report["passed"])
        self.assertEqual(report["missing"], ["DesignTests/testExample"])

    def enumerate_inventory(self, inventory, compiled):
        runner = verification.VerificationRunner.__new__(verification.VerificationRunner)
        runner.evidence = self.root / "evidence"
        runner.suite_records = {"ExampleModules": inventory}
        runner.provenance = {}
        runner._xcode_build_args = Mock(return_value=["xcodebuild"])
        runner._write_manifest = Mock()
        runner._verify_packaged_candidate = Mock()
        suite = {**self.suite, "platform": "macos"}

        def write_enumeration(args, log):
            output = Path(args[args.index("-test-enumeration-output-path") + 1])
            output.write_text(json.dumps({"testNodes": [
                {"nodeType": "Test Case", "nodeIdentifier": identity}
                for identity in compiled
            ]}), encoding="utf-8")

        runner._require_process = write_enumeration
        runner._enumerate_suite(suite, self.root / "enumerate.log")
        return runner

    def test_conditional_only_target_without_compiled_cases_fails_and_retains_inventories(self):
        (self.root / "Design/Tests.swift").write_text(
            "#if DEBUG\nfinal class DesignTests: XCTestCase { func testExample() {} }\n#endif",
            encoding="utf-8",
        )
        inventory = self.inventory()
        with self.assertRaises(verification.GateFailure) as raised:
            self.enumerate_inventory(inventory, ["CoreTests/testExample"])
        self.assertEqual(raised.exception.failure_kind, "inventory_mismatch")
        retained = json.loads((self.root / "evidence/inventory/ExampleModules.json").read_text())
        target = retained["targets"][1]
        self.assertEqual(target["sourceTests"], [])
        self.assertEqual(target["conditionalSourceTestCandidates"], ["DesignTests/testExample"])
        self.assertEqual(target["sourceDeclarationCount"], 1)
        self.assertEqual(target["compiledExecutableTests"], [])
        self.assertEqual(target["compiledExecutableCount"], 0)
        self.assertTrue(target["sourceReconciliation"]["emptyCompiledInventory"])
        self.assertFalse(retained["sourceReconciliation"]["passed"])

    def test_per_target_compiled_and_result_counts_are_retained(self):
        inventory = self.inventory()
        self.enumerate_inventory(inventory, inventory["sourceTests"])
        retained = json.loads((self.root / "evidence/inventory/ExampleModules.json").read_text())
        self.assertEqual(retained["sourceTests"], inventory["sourceTests"])
        for target in retained["targets"]:
            self.assertEqual(target["compiledExecutableTests"], target["sourceTests"])
            self.assertEqual(target["compiledExecutableCount"], 1)
            self.assertTrue(target["sourceReconciliation"]["passed"])
        cases = [{"identifier": "CoreTests/testExample", "result": "passed"}]
        report = verification.reconcile_results(inventory["compiledExecutableTests"], cases, 1)
        verification.record_target_results(inventory["targets"], cases, report)
        self.assertFalse(report["passed"])
        self.assertEqual(inventory["targets"][0]["resultVerification"]["observedCount"], 1)
        self.assertEqual(inventory["targets"][1]["resultVerification"]["observedCount"], 0)
        self.assertEqual(inventory["targets"][1]["resultVerification"]["missing"], ["DesignTests/testExample"])
        self.assertEqual(report["targets"][0]["verification"]["counts"]["passed"], 1)

    def test_conditional_target_with_compiled_case_passes(self):
        (self.root / "Design/Tests.swift").write_text(
            "#if DEBUG\nfinal class DesignTests: XCTestCase { func testExample() {} }\n#endif",
            encoding="utf-8",
        )
        inventory = self.inventory()
        compiled = ["CoreTests/testExample", "DesignTests/testExample"]
        self.enumerate_inventory(inventory, compiled)
        self.assertTrue(inventory["sourceReconciliation"]["passed"])
        self.assertEqual(inventory["targets"][1]["compiledExecutableTests"], ["DesignTests/testExample"])
        cases = [{"identifier": identity, "result": "passed"} for identity in compiled]
        report = verification.reconcile_results(compiled, cases, 2)
        verification.record_target_results(inventory["targets"], cases, report)
        self.assertTrue(report["passed"])
        self.assertEqual([target["resultVerification"]["observedCount"] for target in inventory["targets"]], [1, 1])

    def test_legacy_single_target_descriptor_still_passes(self):
        del self.suite["additionalTargets"]
        self.members = self.members[:1]
        inventory = self.inventory()
        self.assertEqual(inventory["sourceTests"], ["CoreTests/testExample"])
        self.assertEqual(len(inventory["targets"]), 1)
        self.enumerate_inventory(inventory, inventory["sourceTests"])
        self.assertTrue(inventory["sourceReconciliation"]["passed"])
        self.assertEqual(inventory["targets"][0]["compiledExecutableCount"], 1)

    def test_malformed_and_duplicate_additional_descriptors_fail_closed(self):
        for additional in ({}, [None], [{}], [self.suite.copy()]):
            with self.subTest(additional=additional):
                self.suite["additionalTargets"] = additional
                with self.assertRaises(verification.VerificationError):
                    self.inventory()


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
                    verification._validate_modules_test_plan(self.suite, path)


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

        result = verification._modules_native_result_evidence(
            tests, summary, targets, self.expected_context()
        )

        self.assertTrue(result["valid"], result)
        self.assertEqual(len(result["bundles"]), 5)
        self.assertTrue(all(bundle["hasExecutedTest"] for bundle in result["bundles"]))

    def test_missing_bundle_and_empty_bundle_fail_closed(self):
        tests, summary, targets = self.documents()
        del tests["testNodes"][0]["children"][0]
        result = verification._modules_native_result_evidence(
            tests, summary, targets, self.expected_context()
        )
        self.assertFalse(result["valid"])
        self.assertTrue(any("every required" in issue for issue in result["issues"]))

        tests, summary, targets = self.documents()
        tests["testNodes"][0]["children"][0]["children"] = []
        result = verification._modules_native_result_evidence(
            tests, summary, targets, self.expected_context()
        )
        self.assertFalse(result["valid"])
        self.assertTrue(any("no executed test case" in issue for issue in result["issues"]))

    def test_any_reported_skip_or_failure_fails_even_when_other_results_pass(self):
        tests, summary, targets = self.documents()
        tests["testNodes"][0]["children"][0]["children"][0]["children"][0]["result"] = "Skipped"
        result = verification._modules_native_result_evidence(
            tests, summary, targets, self.expected_context()
        )
        self.assertFalse(result["valid"])
        self.assertTrue(any("Skipped" in issue for issue in result["issues"]))

        tests, summary, targets = self.documents()
        tests["testNodes"][0]["children"][0]["children"][0]["children"][0]["result"] = "Failed"
        summary["result"] = "Failed"
        summary["passedTests"] = 4
        summary["failedTests"] = 1
        result = verification._modules_native_result_evidence(
            tests, summary, targets, self.expected_context()
        )
        self.assertFalse(result["valid"])
        self.assertTrue(any("Failed" in issue or "failed" in issue for issue in result["issues"]))

    def test_aggregate_skip_and_empty_summary_fail_closed(self):
        tests, summary, targets = self.documents()
        summary.update(totalTestCount=5, passedTests=4, skippedTests=1)
        result = verification._modules_native_result_evidence(
            tests, summary, targets, self.expected_context()
        )
        self.assertFalse(result["valid"])
        self.assertTrue(any("skipped tests" in issue for issue in result["issues"]))

        tests, summary, targets = self.documents()
        summary.update(totalTestCount=0, passedTests=0)
        result = verification._modules_native_result_evidence(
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
                result = verification._modules_native_result_evidence(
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
                result = verification._modules_native_result_evidence(
                    tests, summary, targets, self.expected_context()
                )
                self.assertFalse(result["valid"], result)
                self.assertFalse(result["explicitSkip"], result)
                self.assertTrue(any("valid skippedTests" in issue for issue in result["issues"]))

    def test_explicit_summary_skip_is_reported_as_skip(self):
        tests, summary, targets = self.documents()
        summary["skippedTests"] = 1
        result = verification._modules_native_result_evidence(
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
                result = verification._modules_native_result_evidence(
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
                result = verification._modules_native_result_evidence(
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
        runner._check_modules_inputs = lambda _suite: None
        runner._reference_artifacts = lambda: {"pair": {
            "nativeSha256": "a" * 64, "descriptorSha256": "b" * 64,
        }}
        result_bundle = evidence / "results/Modules.xcresult"

        def run_process(_args, _log, *, env=None):
            result_bundle.mkdir(parents=True, exist_ok=True)
            return exit_code

        documents = {"tests": tests_document, "summary": summary_document}
        runner._run_process = run_process
        runner._export_xcresult = lambda _bundle, kind, _name, _log: documents[kind]
        log = evidence / "logs/execute_Modules.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(log_text, encoding="utf-8")
        return runner, log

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

            result = json.loads((evidence / "results/Modules-structured-results.json").read_text())
            self.assertEqual(result["executionMode"], "native-test-plan")
            self.assertEqual(result["testPlan"], "ModulesNative")
            self.assertTrue(result["nativeEvidence"]["valid"])
            self.assertNotIn("fallbackNotes", result)
            self.assertNotIn("verification", result)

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

            result = json.loads((evidence / "results/Modules-structured-results.json").read_text())
            self.assertEqual(raised.exception.exit_code, 1)
            self.assertEqual(result["xcodebuildExitCode"], 0)
            self.assertFalse(result["nativeEvidence"]["valid"])
            self.assertEqual(result["resultSource"], "xcresult")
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
            result = json.loads((evidence / "results/Modules-structured-results.json").read_text())
            self.assertFalse(result["nativeEvidence"]["explicitSkip"])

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

            result = json.loads((evidence / "results/Modules-structured-results.json").read_text())
            self.assertEqual(raised.exception.exit_code, 65)
            self.assertEqual(result["xcodebuildExitCode"], 65)


class SourceExpectationTests(unittest.TestCase):
    def test_comments_and_helpers_are_not_test_declarations(self):
        source = """
        final class ExampleTests: XCTestCase {
            // func testCommentedOut() {}
            /* func testBlockCommentedOut() {} */
            func helper() { func testNestedHelper() {} }
            func testRealCase() {}
            let example = "func testStringContent() {}"
        }
        """

        self.assertEqual(
            verification.source_test_declarations(source),
            ["ExampleTests/testRealCase"],
        )

    def test_conditional_methods_are_candidates_not_executable_expectations(self):
        source = """
        final class ExampleTests: XCTestCase {
            func testAlwaysCompiled() {}
            #if os(iOS)
            func testIOSOnly() {}
            #else
            func testOtherPlatformOnly() {}
            #endif
        }
        """

        required, conditional = verification.source_test_expectations(source)
        self.assertEqual(required, ["ExampleTests/testAlwaysCompiled"])
        self.assertEqual(
            conditional,
            ["ExampleTests/testIOSOnly", "ExampleTests/testOtherPlatformOnly"],
        )
        report = verification.reconcile_source_and_enumeration(
            required,
            ["ExampleTests/testAlwaysCompiled"],
            conditional,
        )
        self.assertTrue(report["passed"], report)


class ResultReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.expected = ["ExampleTests/testOne", "ExampleTests/testTwo"]

    def test_all_compiled_cases_pass(self):
        actual = [
            {"identifier": self.expected[0], "result": "Passed"},
            {"identifier": self.expected[1], "result": "Passed"},
        ]
        report = verification.reconcile_results(self.expected, actual, reported_total=2)
        self.assertTrue(report["passed"], report)

    def test_unidentified_passing_extra_is_incomplete_even_when_total_matches(self):
        unidentified_records = [
            ("absent", {"result": "Passed"}),
            ("null", {"identifier": None, "result": "Passed"}),
            ("non-string", {"identifier": 42, "result": "Passed"}),
            ("empty", {"identifier": "", "result": "Passed"}),
            ("whitespace", {"identifier": "   ", "result": "Passed"}),
        ]
        for name, unidentified in unidentified_records:
            actual = [
                {"identifier": self.expected[0], "result": "Passed"},
                {"identifier": self.expected[1], "result": "Passed"},
                unidentified,
            ]
            with self.subTest(identity=name):
                report = verification.reconcile_results(
                    self.expected, actual, reported_total=len(actual)
                )
                self.assertFalse(report["passed"], report)
                self.assertEqual(report["reportedTotal"], report["observedCount"])
                self.assertIn("incomplete", report["issues"])

    def test_xcresult_tree_preserves_case_identity_and_result(self):
        document = {
            "testNodes": [
                {
                    "nodeType": "Test Suite",
                    "name": "PipelineCoordinatorTests",
                    "children": [
                        {
                            "nodeType": "Test Case",
                            "nodeIdentifier": "DatabasePipelineTests/DatabasePipelineTests.PipelineCoordinatorTests/testVerify()",
                            "result": "Passed",
                        }
                    ],
                }
            ]
        }
        self.assertEqual(
            verification._result_nodes(document),
            [{"identifier": "PipelineCoordinatorTests/testVerify", "result": "Passed"}],
        )

    def test_malformed_explicit_identity_cannot_fall_back_to_tree_names(self):
        for malformed in (None, "", 42):
            document = {
                "testNodes": [
                    {
                        "nodeType": "Test Suite",
                        "name": "ExampleTests",
                        "children": [
                            {
                                "nodeType": "Test Case",
                                "name": "testOne()",
                                "nodeIdentifier": malformed,
                                "result": "Passed",
                            }
                        ],
                    }
                ]
            }
            with self.subTest(identity=malformed):
                with self.assertRaisesRegex(
                    verification.VerificationError,
                    "malformed stable identity",
                ):
                    verification._result_nodes(document)

    def test_xcresult_tree_traverses_untyped_grouping_nodes_with_children(self):
        document = {
            "testNodes": [
                [
                    {
                        "name": "Grouping Wrapper",
                        "children": [
                            {
                                "nodeType": "Test Case",
                                "nodeIdentifier": "ExampleTests/testOne",
                                "result": "Passed",
                            }
                        ],
                    }
                ]
            ]
        }

        self.assertEqual(
            verification._result_nodes(document),
            [{"identifier": "ExampleTests/testOne", "result": "Passed"}],
        )

    def test_xcresult_tree_rejects_untyped_nodes_with_unrelated_payloads(self):
        document = {
            "testNodes": [
                {
                    "payload": [
                        {
                            "nodeType": "Test Case",
                            "nodeIdentifier": "ExampleTests/testOne",
                            "result": "Passed",
                        }
                    ]
                }
            ]
        }

        with self.assertRaisesRegex(verification.VerificationError, "must contain children"):
            verification._result_nodes(document)

    def test_xcresult_tree_rejects_unknown_leaf_nodes(self):
        document = {
            "testNodes": [
                {
                    "nodeType": "Test Plan",
                    "children": [
                        {
                            "nodeType": "Future Test Case",
                            "nodeIdentifier": "ExampleTests/testExtra",
                        }
                    ],
                }
            ]
        }

        with self.assertRaisesRegex(verification.VerificationError, "no child results"):
            verification._result_nodes(document)

    def test_xcresult_tree_retains_unexecuted_cases_as_not_run(self):
        document = {
            "testNodes": [
                {
                    "nodeType": "Test Suite",
                    "name": "ExampleTests",
                    "children": [
                        {"nodeType": "Test Case", "nodeIdentifier": "ExampleTests/testOne"},
                        {
                            "nodeType": "Test Case",
                            "nodeIdentifier": "ExampleTests/testTwo",
                            "result": "Passed",
                        },
                    ],
                }
            ]
        }

        result = verification._validate_xcresult_evidence(
            document,
            {"totalTestCount": 2},
            self.expected,
        )

        self.assertTrue(result["valid"])
        self.assertFalse(result["verification"]["passed"])
        self.assertIn("unknown_result", result["verification"]["issues"])
        self.assertEqual(
            result["cases"],
            [
                {"identifier": "ExampleTests/testOne", "result": "Not Run"},
                {"identifier": "ExampleTests/testTwo", "result": "Passed"},
            ],
        )

    def test_xcresult_summary_count_is_read_from_structured_summary(self):
        self.assertEqual(
            verification._summary_count({"totalTestCount": 17, "passedTests": 17}),
            17,
        )
        self.assertIsNone(
            verification._summary_count(
                {"statistics": {"totalTestCount": 17}}
            )
        )
        self.assertEqual(
            verification._summary_count(
                {"totalTestCount": 17, "statistics": {"totalTests": 16}}
            ),
            17,
        )
        for invalid in (True, -1, "17"):
            with self.subTest(invalid=invalid):
                self.assertIsNone(verification._summary_count({"totalTestCount": invalid}))

    def test_missing_extra_duplicate_skipped_failed_and_empty_are_rejected(self):
        scenarios = [
            ([{"identifier": self.expected[0], "result": "Passed"}], 1, "missing"),
            (
                [
                    {"identifier": self.expected[0], "result": "Passed"},
                    {"identifier": "ExampleTests/testExtra", "result": "Passed"},
                ],
                2,
                "extra",
            ),
            (
                [
                    {"identifier": self.expected[0], "result": "Passed"},
                    {"identifier": self.expected[0], "result": "Passed"},
                ],
                2,
                "duplicate",
            ),
            (
                [
                    {"identifier": self.expected[0], "result": "Passed"},
                    {"identifier": self.expected[1], "result": "Skipped"},
                ],
                2,
                "skipped",
            ),
            (
                [
                    {"identifier": self.expected[0], "result": "Passed"},
                    {"identifier": self.expected[1], "result": "Failed"},
                ],
                2,
                "failed",
            ),
            ([], 0, "empty"),
        ]
        for actual, reported_total, expected_issue in scenarios:
            with self.subTest(issue=expected_issue):
                report = verification.reconcile_results(
                    self.expected, actual, reported_total=reported_total
                )
                self.assertFalse(report["passed"])
                self.assertIn(expected_issue, report["issues"])

    def test_incomplete_summary_count_is_rejected(self):
        actual = [
            {"identifier": self.expected[0], "result": "Passed"},
            {"identifier": self.expected[1], "result": "Passed"},
        ]
        report = verification.reconcile_results(self.expected, actual, reported_total=3)
        self.assertIn("incomplete", report["issues"])

    def test_duplicate_expected_inventory_is_rejected(self):
        report = verification.reconcile_results(
            [self.expected[0], self.expected[0]],
            [{"identifier": self.expected[0], "result": "Passed"}],
            reported_total=1,
        )
        self.assertIn("duplicate_expected", report["issues"])

    def test_mac_xctest_output_requires_cases_and_a_complete_summary(self):
        good = """\
Test Case '-[ExampleTests testOne]' passed (0.001 seconds).
Test Case '-[ExampleTests testTwo]' passed (0.001 seconds).
Executed 2 tests, with 0 failures (0 unexpected) in 0.002 (0.003) seconds
"""
        cases, total, issues = verification.parse_xctest_log(good)
        self.assertEqual(total, 2)
        self.assertEqual(len(cases), 2)
        self.assertEqual(issues, [])

        incomplete_cases, incomplete_total, incomplete_issues = verification.parse_xctest_log(
            "Test Case '-[ExampleTests testOne]' passed (0.001 seconds).\n"
        )
        self.assertIsNone(incomplete_total)
        self.assertIn("incomplete", incomplete_issues)
        self.assertEqual(len(incomplete_cases), 1)

    def test_indented_xctest_aggregate_summary_is_parsed(self):
        output = (
            "Test Case '-[ExampleTests testOne]' passed (0.001 seconds).\n"
            "\t Executed 1 test, with 0 failures (0 unexpected) in 0.001 (0.002) seconds\n"
        )

        cases, total, issues = verification.parse_xctest_log(output)

        self.assertEqual(total, 1)
        self.assertEqual(len(cases), 1)
        self.assertEqual(issues, [])

    def test_suite_summaries_are_reconciled_to_final_aggregate_count(self):
        output = """\
Test Case '-[FirstSuite testOne]' passed (0.001 seconds).
\t Executed 1 test, with 0 failures (0 unexpected) in 0.001 (0.002) seconds
Test Case '-[SecondSuite testTwo]' passed (0.001 seconds).
\t Executed 1 test, with 0 failures (0 unexpected) in 0.001 (0.002) seconds
Test Suite 'DatabasePipelineTests.xctest' passed at 2026-11-11 18:00:00.000.
\t Executed 2 tests, with 0 failures (0 unexpected) in 0.002 (0.003) seconds
Test Suite 'All tests' passed at 2026-11-11 18:00:00.001.
\t Executed 2 tests, with 0 failures (0 unexpected) in 0.002 (0.003) seconds
"""

        cases, total, issues = verification.parse_xctest_log(output)

        self.assertEqual(total, 2)
        self.assertEqual(len(cases), 2)
        self.assertEqual(issues, [])

    def test_mac_xctest_skips_and_failures_are_recorded(self):
        output = """\
Test Case '-[ExampleTests testOne]' passed (0.001 seconds).
Test Case '-[ExampleTests testTwo]' skipped (0.001 seconds).
Test Case '-[ExampleTests testThree]' failed (0.001 seconds).
Executed 3 tests, with 1 failure (1 unexpected) in 0.003 (0.004) seconds
"""
        cases, total, issues = verification.parse_xctest_log(output)
        report = verification.reconcile_results(
            ["ExampleTests/testOne", "ExampleTests/testTwo", "ExampleTests/testThree"],
            cases,
            total,
        )
        self.assertEqual([case["result"] for case in cases], ["Passed", "Skipped", "Failed"])
        self.assertEqual(issues, [])
        self.assertIn("skipped", report["issues"])
        self.assertIn("failed", report["issues"])


class SimulatorResultFallbackTests(unittest.TestCase):
    passing_log = """\
Test Case '-[ExampleTests testOne]' passed (0.001 seconds).
Test Case '-[ExampleTests testTwo]' passed (0.001 seconds).
Executed 2 tests, with 0 failures (0 unexpected) in 0.002 (0.003) seconds
"""
    valid_tests = {
        "testNodes": [
            {"nodeType": "Test Case", "nodeIdentifier": "ExampleTests/testOne", "result": "Passed"},
            {"nodeType": "Test Case", "nodeIdentifier": "ExampleTests/testTwo", "result": "Passed"},
        ]
    }

    def make_runner(
        self,
        evidence,
        log_text,
        exit_code,
        *,
        bundle_available=False,
        tests_document=None,
        summary_document=None,
        unavailable_exports=(),
    ):
        runner = verification.VerificationRunner.__new__(verification.VerificationRunner)
        runner.evidence = evidence
        runner.simulator_destination = "platform=iOS Simulator,id=simulator-id"
        runner.derived_data = evidence / "DerivedData"
        runner.candidate = evidence / "candidate/Pokedex.sqlite"
        runner.provenance = {}
        runner.first_failure = None
        runner.gates = {}
        runner.manifest = {}
        runner.suite_records = {
            "ExampleSuite": {
                "compiledExecutableTests": ["ExampleTests/testOne", "ExampleTests/testTwo"]
            }
        }
        runner._xcode_build_args = lambda scheme, destination, action: ["xcodebuild", action]
        def write_fake_process_output(args, log, env=None):
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text(log_text, encoding="utf-8")
            if bundle_available:
                (evidence / "results/ExampleSuite.xcresult").mkdir(parents=True, exist_ok=True)
            return exit_code

        runner._run_process = write_fake_process_output

        documents = {"tests": tests_document, "summary": summary_document}

        def export_result(bundle, kind, name, log):
            if bundle_available:
                bundle.mkdir(parents=True, exist_ok=True)
            if not bundle_available or kind in unavailable_exports:
                return None
            document = documents[kind]
            if document is not None:
                verification.atomic_json(evidence / "results" / f"{name}-{kind}.json", document)
            return document

        runner._export_xcresult = export_result
        return runner

    def execute(self, runner, evidence):
        runner._execute_suite(
            {"name": "ExampleSuite", "scheme": "ExampleSuite", "platform": "ios-simulator"},
            evidence / "logs/execute_ExampleSuite.log",
        )

    def assert_incomplete_result(self, runner, evidence):
        with self.assertRaises(verification.GateFailure) as raised:
            self.execute(runner, evidence)

        result = json.loads((evidence / "results/ExampleSuite-structured-results.json").read_text())
        self.assertNotEqual(raised.exception.exit_code, 0)
        self.assertFalse(result["xcresultEvidenceValid"])
        self.assertTrue(result["xcresultEvidenceIssues"])
        self.assertFalse(result["verification"]["passed"])
        return raised.exception, result

    def test_passing_console_log_cannot_pass_without_result_bundle(self):
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory)
            runner = self.make_runner(evidence, self.passing_log, 0)
            error, result = self.assert_incomplete_result(runner, evidence)

            self.assertIn(error.failure_kind, {"evidence_invalid", "incomplete"})
            self.assertEqual(result["xcodebuildExitCode"], 0)
            self.assertEqual(result["verification"]["counts"]["passed"], 2)
            self.assertTrue((evidence / "logs/execute_ExampleSuite.log").is_file())
            self.assertTrue(any("bundle" in issue.lower() for issue in result["xcresultEvidenceIssues"]))

    def test_successful_structured_xcresult_reconciles_with_compiled_inventory(self):
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory)
            runner = self.make_runner(
                evidence,
                self.passing_log,
                0,
                bundle_available=True,
                tests_document=self.valid_tests,
                summary_document={"totalTestCount": 2},
            )

            self.execute(runner, evidence)

            result = json.loads((evidence / "results/ExampleSuite-structured-results.json").read_text())
            self.assertEqual(result["resultSource"], "xcresult")
            self.assertTrue(result["xcresultEvidenceValid"])
            self.assertEqual(result["verification"]["counts"]["passed"], 2)
            self.assertTrue(result["verification"]["passed"])
            for name in ("ExampleSuite.xcresult", "ExampleSuite-tests.json", "ExampleSuite-summary.json"):
                self.assertTrue((evidence / "results" / name).exists())

    def test_missing_or_invalid_structured_exports_never_use_log_as_success_evidence(self):
        cases = (
            (
                "missing tests export",
                {"tests_document": self.valid_tests, "summary_document": {"totalTestCount": 2}, "unavailable_exports": ("tests",)},
            ),
            (
                "malformed test tree",
                {
                    "tests_document": {
                        "unexpected": {
                            "nodeType": "Test Plan",
                            "children": [
                                {
                                    "nodeType": "Test Case",
                                    "nodeIdentifier": "ExampleTests/testOne",
                                    "result": "Passed",
                                },
                                {
                                    "nodeType": "Test Case",
                                    "nodeIdentifier": "ExampleTests/testTwo",
                                    "result": "Passed",
                                },
                            ],
                        }
                    },
                    "summary_document": {"totalTestCount": 2},
                },
            ),
            (
                "empty test tree",
                {"tests_document": {"testNodes": []}, "summary_document": {"totalTestCount": 0}},
            ),
            (
                "missing summary export",
                {"tests_document": self.valid_tests, "summary_document": {"totalTestCount": 2}, "unavailable_exports": ("summary",)},
            ),
            (
                "malformed summary",
                {"tests_document": self.valid_tests, "summary_document": {"totalTestCount": "2"}},
            ),
            (
                "inconsistent summary count",
                {"tests_document": self.valid_tests, "summary_document": {"totalTestCount": 1}},
            ),
        )
        for label, options in cases:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as directory:
                evidence = Path(directory)
                runner = self.make_runner(
                    evidence,
                    self.passing_log,
                    0,
                    bundle_available=True,
                    **options,
                )
                error, result = self.assert_incomplete_result(runner, evidence)
                self.assertIn(error.failure_kind, {"evidence_invalid", "incomplete"})
                self.assertEqual(result["xcodebuildExitCode"], 0)

    def test_missing_summary_document_is_nonpassing_even_with_passing_console_log(self):
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory)
            runner = self.make_runner(
                evidence,
                self.passing_log,
                0,
                bundle_available=True,
                tests_document=self.valid_tests,
            )

            _, result = self.assert_incomplete_result(runner, evidence)

            self.assertTrue(any("summary" in issue.lower() for issue in result["xcresultEvidenceIssues"]))
            self.assertFalse(result["xcresultEvidenceValid"])
            self.assertIsNone(result["xcresultSummaryCount"])
            self.assertEqual(result["reportedTotalSource"], "xcodebuild-log")

    def test_disk_failure_retains_partial_counts_and_disk_disposition_without_xcresult(self):
        output = """\
Test Case '-[ExampleTests testOne]' passed (0.001 seconds).
xcodebuild: error: No space left on device
"""
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory)
            runner = self.make_runner(evidence, output, 65)

            with self.assertRaises(verification.GateFailure) as raised:
                runner._execute_suite(
                    {"name": "ExampleSuite", "scheme": "ExampleSuite", "platform": "ios-simulator"},
                    evidence / "logs/execute_ExampleSuite.log",
                )

            result = json.loads((evidence / "results/ExampleSuite-structured-results.json").read_text())
            self.assertEqual(raised.exception.exit_code, 65)
            self.assertEqual(raised.exception.failure_kind, "disk_exhaustion")
            self.assertEqual(result["verification"]["observedCount"], 1)
            self.assertIn("incomplete", result["verification"]["issues"])
            self.assertEqual(result["xcodebuildExitCode"], 65)
            self.assertFalse(result["xcresultEvidenceValid"])
            self.assertIn("No space left on device", (evidence / "logs/execute_ExampleSuite.log").read_text())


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
    def test_xcode_enumeration_is_not_wrapped_but_actual_xctest_uses_network_denial(self):
        with tempfile.TemporaryDirectory() as directory:
            evidence = Path(directory) / "evidence"
            evidence.mkdir()
            runner = verification.VerificationRunner.__new__(verification.VerificationRunner)
            runner.evidence = evidence
            runner.derived_data = Path(directory) / "DerivedData"
            runner.work = Path(directory) / "work"
            runner.candidate = Path(directory) / "candidate/Pokedex.sqlite"
            runner.provenance = {}
            runner.suite_records = {
                "DatabasePipelineTests": {
                    "sourceTests": ["ExampleTests/testOne"],
                    "conditionalSourceTestCandidates": [],
                    "compiledExecutableTests": ["ExampleTests/testOne"],
                }
            }
            runner._xcode_build_args = lambda scheme, destination, action: [
                "/usr/bin/xcodebuild", action
            ]
            calls = []
            environments = []
            packaged_checks = []

            def enumerate_without_running_tests(args, log):
                calls.append(args)
                if "-test-enumeration-output-path" in args:
                    output = Path(args[args.index("-test-enumeration-output-path") + 1])
                    output.parent.mkdir(parents=True, exist_ok=True)
                    output.write_text(
                        json.dumps(
                            {
                                "values": [
                                    {
                                        "kind": "plan",
                                        "name": "DatabasePipelineTests",
                                        "children": [
                                            {
                                                "kind": "target",
                                                "name": "DatabasePipelineTests",
                                                "children": [
                                                    {
                                                        "kind": "class",
                                                        "name": "ExampleTests",
                                                        "children": [
                                                            {"kind": "test", "name": "testOne()"}
                                                        ],
                                                    }
                                                ],
                                            }
                                        ],
                                    }
                                ]
                            }
                        ),
                        encoding="utf-8",
                    )
                return 0

            runner._require_process = enumerate_without_running_tests
            runner._verify_packaged_candidate = lambda *args, **kwargs: packaged_checks.append(args)
            runner._write_manifest = lambda: None
            suite = {
                "name": "DatabasePipelineTests",
                "scheme": "DatabasePipelineTests",
                "targetName": "DatabasePipelineTests",
                "targetIdentifier": "test-target",
                "platform": "macos",
            }
            runner._enumerate_suite(suite, evidence / "enumeration.log")
            self.assertEqual(calls[0][0], "/usr/bin/xcodebuild")
            self.assertEqual(packaged_checks, [])
            runner._build_for_testing(suite, evidence / "build-for-testing.log")
            self.assertEqual(packaged_checks[0][1], "macos")

            bundle = runner.derived_data / "Build/Products/Debug/DatabasePipelineTests.xctest"
            bundle.mkdir(parents=True)
            xctest_log = (
                "Test Case '-[ExampleTests testOne]' passed (0.001 seconds).\n"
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

            self.assertEqual(calls[2][0], str(verification.NETWORK_DENIED_XCTEST_RUNNER))
            self.assertEqual(
                environments[0]["LLVM_PROFILE_FILE"],
                str(runner.work / "Profiles" / "DatabasePipelineTests-%p.profraw"),
            )
            self.assertEqual(
                json.loads(
                    (evidence / "results/DatabasePipelineTests-structured-results.json").read_text()
                )["verification"]["counts"]["passed"],
                1,
            )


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

    def test_macos_inventory_precedes_test_build_and_execution(self):
        runner = verification.VerificationRunner.__new__(verification.VerificationRunner)
        runner.configuration = {
            "suites": [{"name": "DatabasePipelineTests", "platform": "macos"}]
        }

        plan_names = [name for name, _action in runner._plan()]
        gate_names = runner._planned_gate_names()

        self.assertLess(
            plan_names.index("enumerate_DatabasePipelineTests"),
            plan_names.index("build_for_testing_DatabasePipelineTests"),
        )
        self.assertLess(
            gate_names.index("enumerate_DatabasePipelineTests"),
            gate_names.index("build_for_testing_DatabasePipelineTests"),
        )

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

    def test_known_infrastructure_and_disk_errors_override_partial_result_classification(self):
        partial = {"issues": ["missing", "incomplete"]}
        self.assertEqual(
            verification.classify_test_result_failure("No space left on device", partial),
            "disk_exhaustion",
        )
        self.assertEqual(
            verification.classify_test_result_failure("Unable to find a destination", partial),
            "infrastructure_unavailable",
        )
        self.assertEqual(
            verification.classify_test_result_failure("pipeline operation timed out", partial),
            "incomplete",
        )

    def test_simulator_boot_and_process_launch_failures_are_infrastructure(self):
        partial = {"issues": ["missing", "incomplete"]}
        self.assertEqual(
            verification.classify_failure(
                "CoreSimulator: Failed to boot device with error attaching its disk image"
            ),
            "infrastructure_unavailable",
        )
        self.assertEqual(
            verification.classify_test_result_failure(
                "process launch failed: [Errno 2] No such file or directory: xcodebuild",
                partial,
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
            runner.provenance = {
                "candidateDatabase": {"sha256": verification.sha256_file(candidate)},
                "packagedCatalogs": [],
            }

            runner._verify_packaged_candidate(
                evidence / "build.log", "ios-simulator", require_app_bundle=True
            )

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
            "cc285d90ea7dc843e52cbe43b3dfc45bf1d6d7872d4cdf431dd3e51602563ad5",
        )

    def test_canonical_registry_requires_every_suite_and_all_target_memberships(self):
        config = verification._load_config()
        suites = config["suites"]
        self.assertEqual(set(config["requiredSuites"]), {suite["name"] for suite in suites})
        self.assertEqual(len(config["requiredSuites"]), len(suites))
        for suite in suites:
            targets = verification._suite_targets(suite)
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

    def test_ui_suite_requires_disposable_simulator_from_registry(self):
        config = verification._load_config()
        ui_suite = next(
            suite
            for suite in config["suites"]
            if any(target["targetName"].endswith("UITests") for target in verification._suite_targets(suite))
        )
        ui_suite["disposableSimulator"] = False
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "suites.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            with self.assertRaisesRegex(verification.VerificationError, "disposable simulator"):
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
    def write_module_result_artifacts(cls, evidence, *, execution_exit=0):
        results = evidence / "results"
        results.mkdir(parents=True, exist_ok=True)
        (results / "Modules.xcresult").mkdir(exist_ok=True)
        tests, summary = cls.module_documents()
        (results / "Modules-tests.json").write_text(json.dumps(tests), encoding="utf-8")
        (results / "Modules-summary.json").write_text(json.dumps(summary), encoding="utf-8")
        native = verification._modules_native_result_evidence(
            tests,
            summary,
            cls.module_targets(),
            verification._modules_native_expected_context(
                cls.module_suite_record(), cls.module_simulator_info()
            ),
        )
        structured = {
            "suite": "Modules",
            "resultSource": "xcresult",
            "executionMode": "native-test-plan",
            "testPlan": "ModulesNative",
            "selectedTargets": sorted(cls.module_target_names),
            "xcodebuildExitCode": execution_exit,
            "xcresultBundleAvailable": True,
            "xcresultTestsExported": True,
            "xcresultSummaryExported": True,
            "nativeEvidence": native,
        }
        (results / "Modules-structured-results.json").write_text(
            json.dumps(structured), encoding="utf-8"
        )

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
            "results/Modules-structured-results.json",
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
                self.write_module_result_artifacts(evidence)
                target = evidence / missing_artifact
                if target.is_dir():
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
            self.write_module_result_artifacts(evidence)

            runner._evidence_completeness(evidence / "completeness.log")

            report = json.loads((evidence / "evidence-completeness.json").read_text())
            self.assertTrue(report["passed"], report)
            tests_path = evidence / "results/Modules-tests.json"
            tests = json.loads(tests_path.read_text())
            tests["devices"][0]["deviceId"] = "different-simulator"
            tests_path.write_text(json.dumps(tests), encoding="utf-8")
            _missing, invalid = runner._validate_simulator_xcresult_artifacts("Modules")
            self.assertTrue(any("destination differs" in item for item in invalid), invalid)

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
            self.assertIn("results/Modules-structured-results.json", report["missingRequiredEvidence"])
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


class SwiftTestingHierarchyTests(unittest.TestCase):
    """Captured with Xcode 27.2 on iOS 27.0, with simulator identifiers removed."""

    def setUp(self):
        folder = Path(__file__).parent / "fixtures/swift-testing"
        self.results, self.summary, self.enumeration = [
            json.loads((folder / (name + ".json")).read_text())
            for name in ("tests", "summary", "enumerated")
        ]
        self.source = """
        @Suite struct FeatureTests {
            @Test func defaults() {}
            @Suite struct Cases {
                @Test(arguments: [1, 2])
                func values(_ value: Int) {}
                @Test func defaults() {}
            }
        }
        final class PreviewTests: XCTestCase {
            func test_Alpha() {}
            func test_Beta() {}
        }
        """
        required, conditional = verification.source_test_expectations(self.source)
        self.targets = [{
            "projectName": "Synthetic", "targetName": "SyntheticTests", "sourceTests": required,
            "conditionalSourceTestCandidates": conditional,
            "testArguments": verification._swift_testing_cases(self.source),
        }]
        self.expected = required
        self.bundle = self.results["testNodes"][0]["children"][0]
        self.parameter = self.bundle["children"][1]["children"][0]["children"][0]

    def report(self):
        return verification._validate_xcresult_evidence(
            self.results, self.summary, self.expected, self.targets
        )["verification"]

    def test_nested_paths_and_parameter_execution(self):
        compiled = verification.extract_enumerated_tests(self.enumeration, self.targets)
        self.assertEqual(sorted(compiled), self.expected)
        self.assertIn("FeatureTests/defaults", compiled)
        self.assertIn("FeatureTests/Cases/defaults", compiled)
        report = self.report()
        self.assertTrue(report["passed"], report)
        self.assertEqual(report["reportedTotal"], 5)
        arguments = [a["name"] for c in report["cases"] for a in c.get("arguments", [])]
        self.assertEqual(arguments, ["1", "2"])

    def test_failure_message_preserves_failed_xctest_and_other_cases(self):
        case = self.bundle["children"][0]["children"][0]
        case.update(result="Failed", children=[self.failure_message()])
        report = self.report()
        self.assertFalse(report["passed"])
        self.assertEqual(report["issues"], ["failed"])
        self.assertEqual(report["counts"], {"passed": 4, "failed": 1, "skipped": 0, "other": 0})
        self.assertEqual([item for item in report["cases"] if item["result"] == "Failed"], [
            {"target": "SyntheticTests", "identifier": "PreviewTests/test_Alpha", "result": "Failed"}
        ])

    @staticmethod
    def failure_message():
        return {"nodeType": "Failure Message", "name": "Snapshot mismatch",
                "sourceLocation": {"filePath": "/Tests/Comparison.swift", "lineNumber": 139}}

    def test_failure_metadata_requires_one_plain_diagnostic_on_failed_xctest(self):
        case = self.bundle["children"][0]["children"][0]
        leaf = self.failure_message()
        location = leaf["sourceLocation"]
        invalid = [
            [leaf, leaf], [leaf, self.parameter["children"][0]], [None],
            [dict(leaf, name=" ")], [dict(leaf, nodeType="Unknown")],
            [dict(leaf, nodeIdentifier="other")], [dict(leaf, children=[leaf])],
            [dict(leaf, sourceLocation={})], [dict(leaf, sourceLocation=dict(location, filePath=""))],
        ]
        invalid.extend([dict(leaf, sourceLocation=dict(location, lineNumber=value))]
                       for value in (True, 0, -1, 1.5, "1"))
        for children in invalid:
            with self.subTest(children=children), patch.dict(case, result="Failed", children=children):
                self.assertIn("evidence_invalid", self.report()["issues"])
        swift_case = self.bundle["children"][1]["children"][1]
        for parent, result in ((case, "Passed"), (case, "Skipped"), (swift_case, "Failed"),
                               (self.parameter, "Failed")):
            with self.subTest(parent=parent["name"], result=result), patch.dict(
                parent, result=result, children=[leaf]
            ):
                self.assertIn("evidence_invalid", self.report()["issues"])

    def test_result_urls_require_exact_project_authority_and_path(self):
        case = self.bundle["children"][0]["children"][0]
        valid = case["nodeIdentifierURL"]
        for prefix in ("invalid://anything", "test://elsewhere/Synthetic", "test://com.apple.xcode/Other",
                       "test://com.apple.xcode/Synthetic/extra", "test://user@com.apple.xcode/Synthetic"):
            with self.subTest(prefix=prefix):
                case["nodeIdentifierURL"] = prefix + "/SyntheticTests/PreviewTests/test_Alpha"
                self.assertFalse(self.report()["passed"])
        case["nodeIdentifierURL"] = valid
        self.assertTrue(self.report()["passed"])
        self.parameter["children"][0]["nodeIdentifierURL"] += "#invalid"
        self.assertFalse(self.report()["passed"])

    def test_parameter_signature_cannot_take_another_pair_of_parentheses(self):
        self.assertTrue(self.report()["passed"])
        case = self.parameter
        for field in ("nodeIdentifier", "identifier", "testIdentifier", "name"):
            with self.subTest(field=field), patch.dict(case, {
                field: case["name" if field == "name" else "nodeIdentifier"] + "()"
            }):
                self.assertFalse(self.report()["passed"])
        case["nodeIdentifierURL"] += "()"
        for argument in case["children"]:
            argument["nodeIdentifierURL"] = argument["nodeIdentifierURL"].replace("?args=", "()?args=")
        self.assertFalse(self.report()["passed"])

    def test_invalid_explicit_container_url(self):
        self.bundle["nodeIdentifierURL"] = "test://com.apple.xcode/Other/SyntheticTests"
        self.assertFalse(self.report()["passed"])

    def test_wrong_target(self):
        self.bundle["name"] = "OtherTests"
        self.assertFalse(self.report()["passed"])
        self.enumeration["values"][0]["children"][0]["name"] = "OtherTests"
        with self.assertRaises(verification.VerificationError):
            verification.extract_enumerated_tests(self.enumeration, self.targets)

    def test_incomplete_or_repeated_parameter(self):
        children = self.parameter["children"]
        children.pop()
        self.assertFalse(self.report()["passed"])
        children.append(children[0])
        self.assertFalse(self.report()["passed"])

    def test_skipped_argument(self):
        self.parameter["children"][0]["result"] = "Skipped"
        self.assertFalse(self.report()["passed"])

    def test_invalid_explicit_identity_cannot_fall_back(self):
        self.parameter["nodeIdentifier"] = "Cases/values(_:)"
        self.assertFalse(self.report()["passed"])

    def test_malformed_or_disabled_declarations(self):
        for text in ("@Test(.disabled()) func f() {}", "@Test func a() {} @Test func a() {}",
                     "@Test(arguments: [1, 1]) func f(_ v: Int) {}"):
            with self.subTest(text=text), self.assertRaises(verification.VerificationError):
                verification.source_test_expectations("@Suite struct Example { " + text + " }")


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

    def test_inherited_modes_prevent_enumeration_build(self):
        runner = verification.VerificationRunner()
        suite = runner._modules_suite()
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(runner, "_xcode_build_args", return_value=["xcodebuild", "test"]),
            patch.object(runner, "_require_process") as build,
        ):
            runner.evidence = Path(temp)
            for key in ("TEST_RUNNER_PIKADEX_CAPTURE_MODE", "PREFIRE_RENDER", "SNAPSHOT_TESTING_RECORD",
                        "PIKADEX_TEST_PROFILE", "PIKADEX_TEST_SIMULATOR"):
                with self.subTest(key=key), patch.dict(verification.os.environ, {key: "record"}):
                    with self.assertRaisesRegex(verification.VerificationError, "Inherited test mode"):
                        runner._enumerate_suite(suite, Path(temp) / "log")
            build.assert_not_called()


if __name__ == "__main__":
    unittest.main()
