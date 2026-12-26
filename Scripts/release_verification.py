#!/usr/bin/env python3
"""Run the shared, evidence-producing PikaDex CI and local verification gate."""

from __future__ import annotations

import contextlib
import datetime as dt
import errno
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import unittest
import uuid
import xml.etree.ElementTree as ET
from typing import TextIO


if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Scripts.pokemon_reference_native import SCOPE as REFERENCE_SCOPE, native_schema
from Scripts.pokemon_reference_projection import encode as reference_json_bytes
from Scripts.pokemon_reference_verification import (
    COEXISTENCE_TYPED_READBACK_FIELDS, FROZEN_CATALOG_COEXISTENCE_MANIFEST, catalog_scope,
    coexistence_companion_path, companion_path, load_baseline, load_coexistence_baseline,
    load_move_baseline, move_typed_binding, verify_typed_fixture,
)


REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_ROOT = REPOSITORY_ROOT / "Scripts"
CONFIG_PATH = SCRIPT_ROOT / "release-verification-suites.json"
PROJECT_PATH = REPOSITORY_ROOT / "Pokedex.xcodeproj"
SCHEME_ROOT = PROJECT_PATH / "xcshareddata" / "xcschemes"
PIPELINE_MANIFEST = SCRIPT_ROOT / "DataPipeline" / "pipeline-manifest.json"
CRAWLER_PIN = SCRIPT_ROOT / "DataPipeline" / "crawler-source.json"
MODULES_LOCK_SHA256 = "9b4d93dbac959344192f4453ad2c8de5c673f4c6e0cd858670fd0deb40436cfc"
PACKAGE_LOCK = SCRIPT_ROOT / "DataPipeline" / "Package.resolved"
REFERENCE_BASELINE = SCRIPT_ROOT / "DataPipeline" / "PokemonReferenceBaseline" / "projection-manifest.json"
PIPELINE_RUNNER = SCRIPT_ROOT / "pokedex-data-pipeline"
NETWORK_DENIED_RUNNER = SCRIPT_ROOT / "run-with-network-denied"
NETWORK_DENIED_XCTEST_RUNNER = SCRIPT_ROOT / "run-xctest-bundle-with-network-denied"
DEFAULT_SIMULATOR_DESTINATION = "platform=iOS Simulator,name=iPhone 17,OS=27.0"
XCODE_OFFLINE_FLAGS = [
    "-disableAutomaticPackageResolution",
    "-onlyUsePackageVersionsFromResolvedFile",
    "-skipPackageUpdates",
]
SOURCE_DATABASE_RELATIVE = Path("Modules/PokedexCore/Resources/Database/Pokedex.sqlite")
DATABASE_SIDECARS = ("-wal", "-shm", "-journal")
PYTHON_REGRESSION_TEST_MODULES = (
    "Scripts.tests.test_release_verification_inventory",
    "Scripts.tests.test_catalog_cache",
    "Scripts.tests.test_ci_catalog_verification",
    "Scripts.tests.test_pokemon_reference_verification",
    "Scripts.tests.test_capture_destinations",
    "Scripts.tests.test_generated_database_selection",
    "Scripts.tests.test_simulator_destination",
)


class VerificationError(RuntimeError):
    pass


class GateFailure(RuntimeError):
    def __init__(self, message: str, exit_code: int = 1, failure_kind: str | None = None,
                 *, native_suite: str | None = None):
        super().__init__(message)
        self.exit_code = max(1, min(int(exit_code), 255))
        self.failure_kind = failure_kind
        self.native_suite = native_suite


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def run_python_test_modules(
    module_names: tuple[str, ...], stream: TextIO | None = None
) -> tuple[int, dict]:
    """Run each required module and return its discovery and execution counts.

    Empty modules, discovery errors, and skipped cases fail the run so the
    required inventory cannot shrink without detection.
    """
    loader = unittest.TestLoader()
    suites = []
    module_counts: dict[str, int] = {}
    discovery_errors: list[str] = []
    empty_modules: list[str] = []

    for module_name in module_names:
        previous_errors = len(loader.errors)
        suite = loader.loadTestsFromName(module_name)
        discovery_failed = len(loader.errors) > previous_errors
        discovered = 0 if discovery_failed else suite.countTestCases()
        module_counts[module_name] = discovered
        if discovery_failed:
            discovery_errors.append(module_name)
        elif discovered == 0:
            empty_modules.append(module_name)
        suites.append(suite)

    result = unittest.TextTestRunner(stream=stream, verbosity=2).run(
        unittest.TestSuite(suites)
    )
    skipped = len(result.skipped)
    summary = {
        "moduleCounts": module_counts,
        "discoveryErrors": discovery_errors,
        "emptyModules": empty_modules,
        "discovered": sum(module_counts.values()),
        "started": result.testsRun,
        "executed": result.testsRun - skipped,
        "skipped": skipped,
        "failures": len(result.failures),
        "errors": len(result.errors),
        "expectedFailures": len(result.expectedFailures),
        "unexpectedSuccesses": len(result.unexpectedSuccesses),
    }
    passed = (
        result.wasSuccessful()
        and skipped == 0
        and not empty_modules
        and not discovery_errors
    )
    summary["outcome"] = "success" if passed else "failure"
    return (0 if passed else 1), summary


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


# Only reviewed image inputs may participate in comparisons. Preserve the other
# published files for historical review, including transcripts and native captures.
ACTIVE_CHECKER_REFERENCES = {
    "dual-default-compact.image.png": "18d84e06c75b8e17c930af38fe97e22b8d83e0fe4ab8996659a01b4873a75bab",
    "dual-earlier-generation.image.png": "6f8d6acc0881a00be8213dacf5ede2fece27ed1ed407e207f02c963136dfd630",
    "dual-equal-types-empty.image.png": "0c4efbc85e5efe07a0cb5e31f581f4f864bcac13d8ab2f21390059fbabd4deaa",
    "dual-failure-retained.image.png": "bd8a81dc59e285d9c1eae6ebc79f2f0ad7e1a235ac84686a377e1554b283e426",
    "dual-forms-narrow.image.png": "f414a4aabb7a5f115774a997617214efd3c97d30fcb0236664ac01adab508f02",
    "dual-large-type-adaptive-grid.image.png": "323eb7981de6efcb3202efe3566d335eb8b4b3c44ea4f5ee5bd0aa013c83e06d",
    "dual-water-ground-regular.image.png": "e5e7092fc39baf6e5448fc7eef87b30f6115c12bdc24ffc8e1e9ab620f885ee2",
}

ARCHIVED_CHECKER_REFERENCES = {
    "component-badge-blue.image.png": "12ab01ae901ec57d4190e79394be6ecc038a4d4c7274e1b78e3a15a81e6d5644",
    "component-effectiveness-double.image.png": "90f89983e2bb04447c0f19f6b2a7057defb0d632152059ee3dc9bfca60d1be13",
    "component-effectiveness-quarter.image.png": "b744ed55abb1264a0d404ad04ade1b096920b0132d2059ace95ff0787eff03eb",
    "component-grid-defense.image.png": "2d3b28e903baebabb9476d6ff8ed3b5a1540da8bde345d0f93872eafc8240c2c",
    "component-grid-offense.image.png": "43ab46b813d24a91e0cc55543f80c700b0f16a3f140b6fa33a0aaf52bdddf06e",
    "component-row-charizard.image.png": "1afaa070810487c34ff589903033a3999bd485876c891e6d9334724ff143a482",
    "component-selector-primary.image.png": "3bff067b86e244e122d66cc0e2f9015bfe02847d7cb6a888ab9795a3a87119e2",
    "component-sprite-candy.image.png": "fe89449951721ccf48fd4db077b002d6798bc6254362cb7ce3da973337ede27f",
    "dual-accessibility-compact.accessibility.png": "9f2cb2c294df6632453a0162b39f227786366498181844ae7645f0ae023f6f02",
    "dual-accessibility-compact.image.png": "1019581cd8af0dd5b3cedc40df8f06b56bfb5792dd57adf7e7583977bdb880f3",
    "dual-accessibility-compact.text.txt": "b16ca395193afb0520ef5ee0b8d9e1aeeac055f2a56f4b7f95cb20137938fce0",
    "dual-default-compact.text.txt": "80ca85e9b8ea7ee916e007bef872b31ab4213cf4d199cf5645d96abb1a09dc6e",
    "dual-destination-failure.image.png": "3c5d9a631107de75a8bc0aa7280273b24896c7671500ae03436cdb5246675441",
    "dual-destination-failure.text.txt": "ed6c3a594fd28711e30dee7b553faac523cb9292dfc1ad1a669237eda95a2dff",
    "dual-duo-inner.accessibility.png": "f4f5b13c4ff619208624a1cc15fecae1a99119f3881868b733203fca142177cf",
    "dual-duo-inner.image.png": "79728c92505c161b4905f2272c846dc5aaf177cc38a401fdea82aa182ec847db",
    "dual-duo-outer.image.png": "46c208570c849f043934513cf75169ac040e11ff9c7684319419098d99b9a8be",
    "dual-equal-types-empty.text.txt": "760efc95afb67a67cff759e6cb3825ed0c2db05e031ae3fe0652dfea75480112",
    "dual-failure-initial.image.png": "bf0285f647860a89788f0e0c60b9ea1664ad43b01744aad5b0dcb135dad97b3e",
    "dual-failure-initial.text.txt": "b9cd21aeabceea2de48e8cfe0d0e14be193f61c7a4fc27f125faada7f174b999",
    "dual-failure-retained.text.txt": "323275925949cfb720d4bcd4818f8b09834a3c75b13614d1bb41f8d1eb91977d",
    "dual-forms-narrow.text.txt": "b16ca395193afb0520ef5ee0b8d9e1aeeac055f2a56f4b7f95cb20137938fce0",
    "dual-loading.image.png": "95c9c493acb844ea24f4029d6c28bb0f75514c85597167d6704d07e064c9c915",
    "dual-water-ground-regular.accessibility.png": "3454abb5c337fac7cdc961ea07731317f90af8f4d5dea32658512c645b3ceebf",
    "dual-water-ground-regular.text.txt": "8537112c0c1d47618d05e1c65688fc3305707e15530a6fe785f0f9b35fffdf35",
}


def _check_checker_references(directory: Path) -> None:
    expected = {**ACTIVE_CHECKER_REFERENCES, **ARCHIVED_CHECKER_REFERENCES}
    if ACTIVE_CHECKER_REFERENCES.keys() & ARCHIVED_CHECKER_REFERENCES.keys():
        raise VerificationError("A checker reference cannot be both active and archived")
    if not directory.is_dir() or directory.resolve() != directory:
        raise VerificationError(f"Missing or aliased checker reference directory: {directory}")
    actual = {entry.name for entry in directory.iterdir()}
    if actual != expected.keys():
        raise VerificationError(f"Checker reference membership changed: {sorted(actual ^ expected.keys())}")
    for name, digest in expected.items():
        path = directory / name
        if (path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1
                or sha256_file(path) != digest):
            raise VerificationError(f"Invalid checker reference: {name}")


def reviewed_input_sparse_roots(source_inputs: list[dict]) -> list[str]:
    """Return pinned crawler checkout directories needed by reviewed inputs."""
    roots = set()
    for item in source_inputs:
        source_path = item.get("path")
        if not isinstance(source_path, str):
            raise VerificationError("Reviewed input has no relative source path")
        path = PurePosixPath(source_path)
        parts = path.parts
        if path.is_absolute() or any(part in {".", ".."} for part in parts):
            raise VerificationError(f"Reviewed input path is not checkout-relative: {source_path}")
        if parts and parts[0] == "Crawlers":
            parts = parts[1:]
            if len(parts) < 2:
                raise VerificationError(f"Reviewed crawler input has no checkout directory: {source_path}")
            roots.add(parts[0])
    if not roots:
        raise VerificationError("Pipeline manifest has no reviewed input directories")
    return sorted(roots)


def atomic_json(path: Path, document: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".tmp.{os.getpid()}")
    temporary.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def _native_expected_context(suite_record: dict, simulator_info: dict) -> dict:
    """Return the checked plan, configuration, and simulator destination."""
    runtime = simulator_info.get("runtime")
    runtime_prefix = "com.apple.CoreSimulator.SimRuntime.iOS-"
    os_version = (
        runtime[len(runtime_prefix):].replace("-", ".")
        if isinstance(runtime, str) and runtime.startswith(runtime_prefix)
        else None
    )
    return {
        "testPlan": suite_record.get("testPlan"),
        "configurationName": suite_record.get("testPlanConfiguration"),
        "device": {
            "deviceId": simulator_info.get("identifier"),
            "deviceName": simulator_info.get("name"),
            "platform": "iOS Simulator",
            "osVersion": os_version,
            **({"osBuildNumber": "24A434"} if suite_record.get("testPlan") == "ModulesNative" else {}),
        },
    }


def _native_result_evidence(
    tests_document: object | None,
    summary_document: object | None,
    targets: list[dict],
    expected_context: dict,
) -> dict:
    """Bind native results to the selected plan and require a pass in each bundle."""
    issues = []
    tests = tests_document if isinstance(tests_document, dict) else {}
    summary = summary_document if isinstance(summary_document, dict) else {}
    expected = {target["targetName"] for target in targets}
    device = expected_context["device"]
    configuration = expected_context["configurationName"]

    def single(document, key):
        rows = document.get(key)
        if isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], dict):
            return rows[0]
        issues.append(f"Missing or ambiguous {key}")
        return {}

    plan = single(tests, "testNodes")
    if (plan.get("nodeType") != "Test Plan" or not expected_context["testPlan"]
            or plan.get("name") != expected_context["testPlan"]):
        issues.append("Unexpected test plan")
    row = single(summary, "devicesAndConfigurations")
    for label, observed in (("test", single(tests, "devices")), ("summary", row.get("device"))):
        if not isinstance(observed, dict) or any(
            not value or observed.get(key) != value for key, value in device.items()
        ):
            issues.append(f"{label} destination differs from resolved simulator")
    config = single(tests, "testPlanConfigurations")
    identifier = config.get("configurationId")
    for observed in (config, row.get("testPlanConfiguration")):
        if (not isinstance(observed, dict) or configuration != "Debug"
                or observed.get("configurationName") != configuration
                or not isinstance(identifier, str) or not identifier
                or observed.get("configurationId") != identifier):
            issues.append("Unexpected test plan configuration")

    counts = {}
    failed = bool(summary.get("testFailures"))
    skipped = False
    if failed or tests.get("errors") not in (None, []) or summary.get("errors") not in (None, []):
        issues.append("Native export reported errors or failed tests")
    for key in ("totalTestCount", "passedTests", "failedTests", "skippedTests"):
        value = summary.get(key)
        if type(value) is not int or value < 0:
            issues.append(f"Summary has no valid {key}")
        else:
            counts[key] = value
    if not counts.get("totalTestCount"):
        issues.append("Summary has no executed tests")
    elif counts["totalTestCount"] < len(expected):
        issues.append("Fewer tests than required bundles")
    if counts.get("passedTests") != counts.get("totalTestCount"):
        issues.append("Summary pass count differs from total")
    for source in (counts, row):
        for key, label in (("failedTests", "failed"), ("skippedTests", "skipped")):
            value = source.get(key, 0)
            if type(value) is not int or value < 0:
                issues.append(f"Destination has invalid {key} count")
            elif value:
                issues.append(f"Native result reported {value} {label} tests")
                failed |= key == "failedTests"
                skipped |= key == "skippedTests"

    bundles = {}

    def check_status(result):
        nonlocal failed, skipped
        if result != "Passed":
            issues.append(f"Native result reported {result!r}")
            failed |= str(result).casefold() in {"fail", "failed"}
            skipped |= str(result).casefold() in {"skip", "skipped"}

    def visit(node, bundle=None):
        if not isinstance(node, dict) or not isinstance(node.get("nodeType"), str):
            issues.append("Malformed native result node")
            return
        kind = node["nodeType"]
        if kind in ("target", "Unit test bundle"):
            name = str(node.get("name")).removesuffix(".xctest")
            if bundle or name in bundles or name not in expected:
                issues.append(f"Unexpected or duplicate bundle {name}")
                return
            bundle = name
            bundles[name] = False
        if kind in ("Test Case", "Test Method", "Test"):
            if bundle is None:
                issues.append("Test outside a required bundle")
            elif node.get("result") == "Passed":
                bundles[bundle] = True
            check_status(node.get("result"))
        elif "result" in node or kind in ("target", "Unit test bundle", "Test Plan"):
            check_status(node.get("result"))
        children = node.get("children", [])
        if not isinstance(children, list):
            issues.append("Malformed native result children")
            return
        for child in children:
            visit(child, bundle)

    check_status(summary.get("result"))
    visit(plan)
    if not expected or bundles.keys() != expected:
        issues.append("Results do not contain every required bundle")
    if not all(bundles.values()):
        issues.append("One or more bundles have no executed test case")
    return {
        "valid": not issues, "issues": sorted(set(issues)),
        "summaryCounts": counts, "configurationId": identifier,
        "bundles": [{"targetName": name, "hasExecutedTest": ran} for name, ran in sorted(bundles.items())],
        "explicitSkip": skipped, "explicitFailure": failed,
    }


def _database_result(log: str) -> dict:
    """Require the isolated XCTest runner's final All tests aggregate."""
    match = re.search(
        r"(?m)^Test Suite 'All tests' passed[^\n]*\n[ \t]*Executed (\d+) tests?, "
        r"with (?:(\d+) tests? skipped and )?(\d+) failures? \((\d+) unexpected\)"
        r"(?: in [^\n]*)?\s*\Z",
        log,
    )
    total, skipped, failed, unexpected = map(int, match.groups("0")) if match else (0, 0, 0, 0)
    skip = bool(skipped or re.search(r"(?m)^Test Case .+ skipped\b", log))
    failure = bool(failed or unexpected or re.search(r"(?m)^Test (?:Case|Suite) .+ failed\b", log))
    return {
        "totalTestCount": total, "explicitSkip": skip, "explicitFailure": failure,
        "valid": total > 0 and not (skip or failure),
    }


def classify_failure(log_text: str) -> str:
    lowered = log_text.lower()
    if "no space left on device" in lowered or "enospc" in lowered:
        return "disk_exhaustion"
    if any(
        phrase in lowered
        for phrase in (
            "unable to find a destination",
            "no available destinations",
            "simulator device is not available",
            "failed to boot device",
            "unable to boot device",
            "could not boot device",
            "failed to boot simulator",
            "unable to boot simulator",
            "simulator device returned an error",
            "com.apple.coresimulator.simerror",
            "process launch failed:",
            "xcodebuild: error: tool 'xcodebuild' requires xcode",
            "xcode-select: error",
            "unknown option",
            "invalid option",
            "could not resolve host",
            "failed to connect to github.com",
            "network is unreachable",
            "unable to access 'https://github.com/",
        )
    ):
        return "infrastructure_unavailable"
    if "test case" in lowered and (" failed" in lowered or "assertion" in lowered):
        return "test_failure"
    return "gate_failure"


def _require_native_success(name: str, code: int, log: str, result: dict) -> None:
    failure = classify_failure(log) if code else None
    if failure in {None, "gate_failure"}:
        if result["explicitFailure"]:
            failure = "test_failure"
        elif result["explicitSkip"]:
            failure = "unexpected_skip"
        elif not result["valid"]:
            failure = "evidence_invalid"
    if failure:
        raise GateFailure(
            f"{name} native execution failed ({failure}): {result.get('issues', [])}",
            code or 1, failure, native_suite=name if code != 0 else None,
        )


def _load_config(path: Path = CONFIG_PATH) -> dict:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise VerificationError(f"Could not load suite configuration {path}: {error}") from error
    required = document.get("requiredSuites")
    suites = document.get("suites")
    if not isinstance(required, list) or not isinstance(suites, list):
        raise VerificationError("Suite configuration requires requiredSuites and suites arrays")
    names = [suite.get("name") for suite in suites if isinstance(suite, dict)]
    if len(names) != len(suites) or len(names) != len(set(names)):
        raise VerificationError("Suite configuration contains malformed or duplicate suite names")
    if (
        any(not isinstance(name, str) or not name for name in required)
        or len(required) != len(set(required))
        or set(required) != set(names)
    ):
        raise VerificationError("Every suite in the canonical registry must be required exactly once")
    for suite in suites:
        targets = _suite_targets(suite)
        expected_platform = "macos" if suite["name"] == "DatabasePipelineTests" else "ios-simulator"
        if (suite.get("platform") != expected_platform
                or bool(suite.get("testPlan")) != (expected_platform == "ios-simulator")
                or "disposableSimulator" in suite or suite.get("scheme") != suite["name"]
                or suite["name"].endswith("UITests")
                or any(target["targetName"].endswith("UITests") for target in targets)):
            raise VerificationError("Unsupported suite selection in the release registry")
    return document


def _suite_targets(suite: dict) -> list[dict]:
    """Read the suite's primary target and any additional target descriptors."""
    additional = suite.get("additionalTargets", [])
    if not isinstance(additional, list):
        raise VerificationError("additionalTargets must be an array")
    targets = [suite, *additional]
    for target in targets:
        if (
            not isinstance(target, dict)
            or any(not isinstance(target.get(key), str) or not target[key]
                   for key in ("targetName", "targetIdentifier"))
        ):
            raise VerificationError("Each suite target requires a name and identifier")
    for key in ("targetName", "targetIdentifier"):
        if len({target[key] for target in targets}) != len(targets):
            raise VerificationError(f"Suite contains duplicate {key} values")
    return targets


def verify_scheme_and_target_membership(root: Path, suite: dict) -> dict:
    """Validate the configured suite selection before execution."""
    targets = _suite_targets(suite)
    scheme_path = SCHEME_ROOT / f"{suite['scheme']}.xcscheme"
    if not scheme_path.is_file():
        raise VerificationError(f"Shared Xcode scheme is missing: {scheme_path.name}")
    scheme = ET.parse(scheme_path).getroot()
    if suite.get("testPlan"):
        references = scheme.findall("./TestAction/TestPlans/TestPlanReference")
        if (
            len(references) != 1
            or references[0].get("reference") != f"container:{suite['testPlanPath']}"
            or references[0].get("default", "NO").upper() != "YES"
            or scheme.findall("./TestAction/Testables/TestableReference")
        ):
            raise VerificationError(f"Scheme {suite['scheme']} does not select its native test plan")
        test_action = scheme.find("./TestAction")
        plan_path = root / suite["testPlanPath"]
        if plan_path.is_symlink() or not plan_path.is_file() or plan_path.resolve() != plan_path:
            raise VerificationError(f"Native test plan is missing or aliased: {suite['testPlanPath']}")
        plan = _validate_test_plan(suite, plan_path)
        if test_action is None or test_action.get("buildConfiguration") != plan["configuration"]:
            raise VerificationError("Native test plan configuration differs from the scheme TestAction")
        return {
            "scheme": suite["scheme"],
            "testPlan": suite["testPlan"],
            "targets": [
                {"targetName": item["targetName"], "targetIdentifier": item["targetIdentifier"]}
                for item in targets
            ],
            "testPlanConfiguration": plan["configuration"],
        }
    testables = scheme.findall("./TestAction/Testables/TestableReference")
    references = scheme.findall("./TestAction/Testables/TestableReference/BuildableReference")
    if (scheme.find("./TestAction") is None or scheme.find("./TestAction/TestPlans") is not None
            or scheme.find("./TestAction").get("buildConfiguration") != "Debug"
            or len(testables) != 1 or testables[0].get("skipped") != "NO"
            or len(references) != 1 or len(targets) != 1
            or references[0].get("BlueprintIdentifier") != suite["targetIdentifier"]
            or references[0].get("BlueprintName") != suite["targetName"]):
        raise VerificationError("Database scheme must select the required Debug bundle")
    return {"scheme": suite["scheme"], "targets": [
        {"targetName": suite["targetName"], "targetIdentifier": suite["targetIdentifier"]}
    ]}


def _validate_test_plan(suite: dict, path: Path) -> dict:
    """Bind the checked-in plan to the required targets and Debug locale."""
    name = suite["name"] + "Native"
    if suite.get("testPlan") != name or suite.get("testPlanPath") != name + ".xctestplan":
        raise VerificationError("Unexpected native test plan identity")
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise VerificationError(f"Could not read Native test plan: {error}") from error
    if not isinstance(document, dict) or document.get("version") != 1:
        raise VerificationError("Native test plan has an unsupported document format")
    default_options = document.get("defaultOptions")
    if (
        not isinstance(default_options, dict)
        or any(key in default_options for key in ("selectedTests", "skippedTests", "testFilters"))
    ):
        raise VerificationError("Native test plan has unsupported default test filters")
    targets = _suite_targets(suite)
    expected = {
        target["targetName"]: target["targetIdentifier"]
        for target in targets
    }
    configured = document.get("testTargets")
    if not isinstance(configured, list):
        raise VerificationError("Native test plan has no testTargets array")
    observed = {}
    for item in configured:
        if not isinstance(item, dict) or not isinstance(item.get("target"), dict):
            raise VerificationError("Native test plan has a malformed target")
        target = item["target"]
        name = target.get("name")
        identifier = target.get("identifier")
        if (
            not isinstance(name, str)
            or not isinstance(identifier, str)
            or target.get("containerPath") != "container:Pokedex.xcodeproj"
            or name in observed
            or not isinstance(item.get("parallelizable"), bool)
        ):
            raise VerificationError("Native test plan target identity or options are invalid")
        if item.get("skippedTests") != [] or item.get("selectedTests") not in (None, []):
            raise VerificationError(f"Native test plan filters {name}")
        observed[name] = identifier
    if observed != expected:
        raise VerificationError("Native test plan targets differ from the required bundle targets")
    parallelizable = {
        item["target"]["name"]: item["parallelizable"] for item in configured
    }
    if parallelizable != {name: name == "PokedexCoreTests" for name in expected}:
        raise VerificationError("Native test plan changed target parallelization")
    configurations = document.get("configurations")
    if not isinstance(configurations, list) or len(configurations) != 1:
        raise VerificationError("Native test plan must have one Debug configuration")
    configuration = configurations[0]
    options = configuration.get("options") if isinstance(configuration, dict) else None
    if (
        not isinstance(configuration, dict)
        or configuration.get("name") != "Debug"
        or not isinstance(options, dict)
        or options != ({"language": "en", "region": "US"} if suite["name"] == "Modules" else {})
    ):
        raise VerificationError("Native test plan must preserve Debug and suite locale")
    return {"configuration": configuration["name"], "targets": sorted(observed)}


def _parse_destination(value: str) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for item in value.split(","):
        if "=" in item:
            key, content = item.split("=", 1)
            parsed[key.strip()] = content.strip()
    return parsed


def resolve_simulator_descriptor(destination_text: str, inventory: dict) -> dict:
    """Return the matching simulator's name, ID, runtime, and device type."""
    requested = _parse_destination(destination_text)
    if requested.get("platform") != "iOS Simulator":
        raise VerificationError("The simulator destination must use platform=iOS Simulator")
    devices = inventory.get("devices")
    if not isinstance(devices, dict):
        raise VerificationError("Simulator inventory does not contain a devices map")
    candidates = []
    for runtime, runtime_devices in devices.items():
        if "iOS" not in runtime or not isinstance(runtime_devices, list):
            continue
        for device in runtime_devices:
            if not isinstance(device, dict) or not device.get("isAvailable", True):
                continue
            if requested.get("id") and device.get("udid") != requested["id"]:
                continue
            if requested.get("name") and device.get("name") != requested["name"]:
                continue
            if requested.get("OS"):
                normalized = requested["OS"].replace(".", "-")
                if not runtime.endswith(normalized) and runtime.split(".")[-1] != requested["OS"]:
                    runtime_digits = runtime.rsplit("iOS-", 1)[-1].replace("-", ".")
                    if runtime_digits != requested["OS"]:
                        continue
            candidates.append((runtime, device))
    if len(candidates) != 1:
        raise VerificationError(
            f"Simulator destination resolved to {len(candidates)} available devices: {destination_text}"
        )
    runtime, device = candidates[0]
    identifier = device.get("udid")
    device_type = device.get("deviceTypeIdentifier")
    if not isinstance(identifier, str) or not isinstance(device_type, str) or not device_type:
        raise VerificationError("Resolved simulator is missing its identifier or device type")
    try:
        uuid.UUID(identifier)
    except ValueError as error:
        raise VerificationError("Resolved simulator has an invalid device identifier") from error
    return {
        "name": device.get("name"),
        "identifier": identifier,
        "runtime": runtime,
        "deviceTypeIdentifier": device_type,
    }


class VerificationRunner:
    macro_validation_flags: tuple[str, ...] = ()

    def __init__(self) -> None:
        self.root_input = Path(
            os.environ.get("PIKADEX_RELEASE_BUILD_ROOT", str(REPOSITORY_ROOT / "build" / "release-verification"))
        )
        if not self.root_input.is_absolute():
            self.root_input = (Path.cwd() / self.root_input).absolute()
        self.root = self.root_input
        self.evidence = self.root / "evidence"
        self.work = self.root / "work"
        self.failure_reserve = self.work / ".failure-reserve"
        self.derived_data = self.work / "DerivedData"
        self.pipeline_output = self.work / "PipelineOutput"
        self.crawler_root = self.work / "PikaDexCrawlers"
        self.candidate = self.pipeline_output / "candidate" / "Pokedex.sqlite"
        self.simulator_destination_text = os.environ.get(
            "PIKADEX_SIMULATOR_DESTINATION", DEFAULT_SIMULATOR_DESTINATION
        )
        self.simulator_destination = ""
        self.simulator_info: dict = {}
        self.configuration_error = None
        try:
            self.configuration = _load_config()
        except VerificationError as error:
            self.configuration_error = str(error)
            self.configuration = {"requiredSuites": [], "suites": []}
        self.suite_records: dict[str, dict] = {}
        self.source_database_snapshot: dict | None = None
        self.initial_lock_sha = ""
        self.initial_workspace_lock = None
        self.gates: dict[str, dict] = {}
        self.first_failure: dict | None = None
        self.manifest: dict = {}
        self.provenance: dict = {}
        self.root_marker = self.root / ".pokedex-release-verification"
        self.gate_names = self._planned_gate_names()

    def _check_modules_inputs(self) -> None:
        """Check the pinned inputs before and after each Modules invocation."""
        forbidden = ("PIKADEX_CAPTURE_", "PREFIRE_RENDER", "SNAPSHOT_TESTING_RECORD",
                     "PIKADEX_TEST_PROFILE", "PIKADEX_TEST_SIMULATOR")
        if any(word in key for key in os.environ for word in forbidden):
            raise VerificationError("Inherited test mode")
        device = self.simulator_info
        if (not device.get("identifier")
                or self.simulator_destination != f"platform=iOS Simulator,id={device['identifier']}"
                or device.get("runtime") != "com.apple.CoreSimulator.SimRuntime.iOS-27-0"
                or device.get("deviceTypeIdentifier") != "com.apple.CoreSimulator.SimDeviceType.iPhone-17"):
            raise VerificationError("Unexpected Modules destination")

        _check_checker_references(REPOSITORY_ROOT / "ModuleTests/PokedexRenderingTests/References")
        workspace_lock = PROJECT_PATH / "project.xcworkspace/xcshareddata/swiftpm/Package.resolved"
        for lock in (PACKAGE_LOCK, workspace_lock):
            if (lock.resolve(strict=True) != lock or not lock.is_file() or lock.stat().st_nlink != 1
                    or sha256_file(lock) != MODULES_LOCK_SHA256):
                raise VerificationError(f"Unexpected package lock: {lock}")
        pins = json.loads(PACKAGE_LOCK.read_bytes())["pins"]
        checkouts = self.derived_data / "SourcePackages/checkouts"
        if len(pins) != 24 or checkouts.resolve(strict=True) != checkouts:
            raise VerificationError("Unexpected dependency graph")
        for pin in pins:
            matches = [path for path in checkouts.iterdir() if path.name.lower() == pin["identity"]]
            if len(matches) != 1 or matches[0].resolve(strict=True) != matches[0]:
                raise VerificationError(f"Missing or aliased checkout: {pin['identity']}")
            git = ["/usr/bin/git", "-C", str(matches[0])]
            revision = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
            if (revision != pin["state"]["revision"]
                    or subprocess.check_output([*git, "status", "--porcelain"])):
                raise VerificationError(f"Dependency drift: {pin['identity']}")

    def _planned_gate_names(self) -> list[str]:
        names = [
            "preflight",
            "crawler_provision",
            "toolchain_capture",
            "package_provision",
            "network_isolation_probe",
            "catalog_verify",
            "candidate_database_binding",
            "pokedex_build",
        ]
        names.extend(name for name, _ in self._suite_plan())
        names.extend(["source_database_integrity", "evidence_completeness"])
        return names

    def _write_manifest(self) -> None:
        if not self.evidence.exists():
            return
        self.manifest.update(
            {
                "updatedAt": utc_now(),
                "runState": (
                    "failed"
                    if self.first_failure
                    else "passed"
                    if self.manifest.get("runState") == "passed"
                    else "in_progress"
                ),
                "firstFailure": self.first_failure,
                "secondaryFailures": self.manifest.get("secondaryFailures", []),
                "gates": self.gates,
                "suites": self.suite_records,
            }
        )
        atomic_json(self.evidence / "manifest.json", self.manifest)

    def _record_secondary_failure(self, gate: str, error: Exception) -> None:
        """Retain downstream errors without replacing the first failure."""
        if self.first_failure is None:
            return
        if not isinstance(getattr(self, "manifest", None), dict):
            self.manifest = {}
        self.manifest.setdefault("secondaryFailures", []).append({
            "gate": gate,
            "type": type(error).__name__,
            "message": str(error),
        })

    def _reserve_failure_space(self) -> None:
        """Keep a small writable margin for recording a disk-exhaustion failure."""
        with self.failure_reserve.open("wb") as reserve:
            reserve.write(b"\xa5" * (2 * 1024 * 1024))
            reserve.flush()
            os.fsync(reserve.fileno())

    def _release_failure_reserve(self) -> None:
        try:
            self.failure_reserve.unlink()
        except FileNotFoundError:
            pass

    def _validate_root(self) -> None:
        lexical = self.root_input
        inspected = Path(lexical.anchor)
        for component in lexical.parts[1:]:
            inspected = inspected / component
            if inspected.is_symlink():
                raise VerificationError(f"Verification root contains a symbolic-link component: {inspected}")
        resolved = lexical.resolve(strict=False)
        protected = [Path("/"), Path.home().resolve(), REPOSITORY_ROOT.resolve()]
        for path in protected:
            if resolved == path or path.is_relative_to(resolved):
                if path == REPOSITORY_ROOT.resolve() and resolved.is_relative_to(REPOSITORY_ROOT.resolve() / "build"):
                    continue
                raise VerificationError(f"Verification root overlaps a protected path: {resolved}")
        repository_build = REPOSITORY_ROOT / "build"
        if resolved.is_relative_to(REPOSITORY_ROOT.resolve()) and not resolved.is_relative_to(repository_build.resolve()):
            raise VerificationError("A verification root inside the checkout must be beneath build/")
        if self.root.exists():
            root_information = self.root.lstat()
            if (
                not stat.S_ISDIR(root_information.st_mode)
                or root_information.st_uid != os.getuid()
                or root_information.st_mode & 0o022
            ):
                raise VerificationError(f"Verification root is not a private, owned directory: {self.root}")
        if self.root.exists() and not self.root_marker.exists():
            if any(self.root.iterdir()):
                raise VerificationError(f"Existing verification root is not owned by this runner: {self.root}")
        if self.root_marker.is_symlink():
            raise VerificationError(f"Verification root ownership marker cannot be a symbolic link: {self.root_marker}")
        if self.root_marker.exists():
            marker_information = self.root_marker.lstat()
            if (
                not stat.S_ISREG(marker_information.st_mode)
                or marker_information.st_uid != os.getuid()
                or marker_information.st_mode & 0o022
            ):
                raise VerificationError(f"Verification root ownership marker is unsafe: {self.root_marker}")
            if self.root_marker.read_text(encoding="utf-8") != "PikaDex A2 verification runner owns this directory.\n":
                raise VerificationError(f"Verification root ownership marker is invalid: {self.root_marker}")

    def _initialize(self) -> None:
        self._validate_root()
        self.root.mkdir(parents=True, exist_ok=True)
        self._validate_root()
        if self.root_marker.is_symlink():
            raise VerificationError(f"Verification root ownership marker cannot be a symbolic link: {self.root_marker}")
        self.root_marker.write_text("PikaDex A2 verification runner owns this directory.\n", encoding="utf-8")
        for owned in (self.evidence, self.work):
            if owned.is_symlink():
                raise VerificationError(f"Runner-owned path is a symbolic link: {owned}")
            if owned.exists():
                shutil.rmtree(owned)
            owned.mkdir(parents=True)
        self.gates = {
            name: {"status": "not_run", "exitCode": None, "failureKind": None}
            for name in self.gate_names
        }
        for name in self.gate_names:
            (self.evidence / "logs" / f"{name}.log").parent.mkdir(parents=True, exist_ok=True)
            (self.evidence / "logs" / f"{name}.log").touch()
            (self.evidence / "logs" / f"{name}.exit").write_text("not_run\n", encoding="utf-8")
        task_name = getattr(self, "task_name", "PikaDex release verification")
        workflow_identity = getattr(self, "_workflow_identity", None)
        self.manifest = {
            "schemaVersion": 1,
            "task": task_name,
            "startedAt": utc_now(),
            "repository": "danielbyon/PikaDex",
            "repositoryRoot": str(REPOSITORY_ROOT),
            "configuredSimulatorDestination": self.simulator_destination_text,
            "requiredSuites": sorted(self.configuration["requiredSuites"]),
            "suiteConfigurationError": self.configuration_error,
            "artifactRoot": "evidence/",
            "initializationState": "started",
        }
        if callable(workflow_identity):
            self.manifest["workflowIdentity"] = workflow_identity()
        self.provenance = {"initializationState": "started"}
        if callable(workflow_identity):
            self.provenance["workflowIdentity"] = workflow_identity()
        atomic_json(self.evidence / "provenance.json", self.provenance)
        self._write_manifest()
        self._reserve_failure_space()
        self.initial_lock_sha = sha256_file(PACKAGE_LOCK)
        workspace_lock = PROJECT_PATH / "project.xcworkspace" / "xcshareddata" / "swiftpm" / "Package.resolved"
        self.initial_workspace_lock = self._lock_snapshot(workspace_lock)
        self.source_database_snapshot = self._snapshot_source_database()
        self.manifest = {
            "schemaVersion": 1,
            "task": task_name,
            "startedAt": utc_now(),
            "repository": "danielbyon/PikaDex",
            "repositoryRoot": str(REPOSITORY_ROOT),
            "configuredSimulatorDestination": self.simulator_destination_text,
            "requiredSuites": sorted(self.configuration["requiredSuites"]),
            "suiteConfigurationError": self.configuration_error,
            "artifactRoot": "evidence/",
            "artifactPolicy": [
                "manifest, inventories, full gate logs and statuses, per-suite xcresult bundles, structured XCTest results, provenance, and pipeline validation reports",
                "DerivedData, build products, source copies, and the generated SQLite candidate are excluded",
            ],
        }
        if callable(workflow_identity):
            self.manifest["workflowIdentity"] = workflow_identity()
        self.provenance = {
            "source": self._source_provenance(),
            "packageLock": {
                "path": "Scripts/DataPipeline/Package.resolved",
                "sha256Before": self.initial_lock_sha,
                "workspaceLockBefore": self.initial_workspace_lock,
            },
            "pipelineManifest": {
                "path": "Scripts/DataPipeline/pipeline-manifest.json",
                "sha256": sha256_file(PIPELINE_MANIFEST),
                "reviewedSourceInputCount": len(json.loads(PIPELINE_MANIFEST.read_text(encoding="utf-8"))["sourceInputs"]),
            },
            "sourceDatabaseBefore": self.source_database_snapshot,
        }
        atomic_json(self.evidence / "provenance.json", self.provenance)
        self._write_manifest()

    def _snapshot_source_database(self) -> dict:
        """Capture database and sidecar content plus metadata before and after the gate."""
        database = REPOSITORY_ROOT / SOURCE_DATABASE_RELATIVE
        result = {}
        for suffix in ("", *DATABASE_SIDECARS):
            path = Path(str(database) + suffix)
            metadata = path.stat() if path.is_file() and not path.is_symlink() else None
            result[path.name] = {
                "present": metadata is not None,
                "sha256": sha256_file(path) if metadata is not None else None,
                "bytes": metadata.st_size if metadata is not None else None,
                "modifiedAtNs": metadata.st_mtime_ns if metadata is not None else None,
                "changedAtNs": metadata.st_ctime_ns if metadata is not None else None,
                "inode": metadata.st_ino if metadata is not None else None,
                "mode": stat.S_IMODE(metadata.st_mode) if metadata is not None else None,
                "symlink": path.is_symlink(),
            }
        return result

    @staticmethod
    def _lock_snapshot(path: Path) -> dict:
        if path.is_symlink():
            return {"state": "symlink"}
        if not path.is_file():
            return {"state": "absent"}
        return {"state": "file", "sha256": sha256_file(path), "bytes": path.stat().st_size}

    def _source_provenance(self) -> dict:
        def git(args: list[str]) -> str:
            result = subprocess.run(
                ["/usr/bin/git", "-C", str(REPOSITORY_ROOT), *args],
                capture_output=True,
                text=True,
                check=False,
            )
            if result.returncode:
                raise VerificationError(f"Could not record source provenance: {result.stderr.strip()}")
            return result.stdout

        status = git(["status", "--porcelain", "--untracked-files=all"])
        changed_paths = []
        for line in status.splitlines():
            relative = line[3:]
            path = REPOSITORY_ROOT / relative
            entry = {"status": line[:2], "path": relative}
            if path.is_file() and not path.is_symlink():
                entry["sha256"] = sha256_file(path)
            changed_paths.append(entry)
        return {
            "head": git(["rev-parse", "HEAD"]).strip(),
            "branch": git(["branch", "--show-current"]).strip(),
            "workingTreeClean": not bool(status),
            "changedPaths": changed_paths,
            "statusSha256": hashlib.sha256(status.encode("utf-8")).hexdigest(),
        }

    def _run_process(self, args: list[str], log_path: Path, env: dict | None = None) -> int:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("ab") as log:
            log.write(("$ " + " ".join(args) + "\n").encode("utf-8", errors="replace"))
            log.flush()
            try:
                process = subprocess.Popen(
                    args,
                    cwd=REPOSITORY_ROOT,
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    errors="replace",
                    bufsize=1,
                )
            except OSError as error:
                log.write(f"process launch failed: {error}\n".encode())
                return 127
            assert process.stdout is not None
            try:
                for line in process.stdout:
                    log.write(line.encode("utf-8", errors="replace"))
                    if re.search(r"(^|\s)(error:|warning:)|Test (Suite|Case)|Executed \d+ tests|BUILD (SUCCEEDED|FAILED)|TEST (SUCCEEDED|FAILED)", line, re.IGNORECASE):
                        print(line.rstrip(), flush=True)
            except OSError:
                try:
                    process.stdout.close()
                except OSError:
                    pass
                try:
                    if process.poll() is None:
                        process.terminate()
                except OSError:
                    pass
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    try:
                        process.kill()
                    except OSError:
                        pass
                    process.wait()
                raise
            return process.wait()

    def _gate(self, name: str, action) -> bool:
        record = self.gates[name]
        log_path = self.evidence / "logs" / f"{name}.log"
        print(f"Gate started: {name}", flush=True)
        try:
            record["status"] = "running"
            record["startedAt"] = utc_now()
            (self.evidence / "logs" / f"{name}.exit").write_text("in_progress\n", encoding="utf-8")
            self._write_manifest()
            code = action(log_path)
            if code not in (None, 0):
                text = log_path.read_text(encoding="utf-8", errors="replace")
                raise GateFailure(f"{name} exited with status {code}", code, classify_failure(text))
            record["status"] = "passed"
            record["exitCode"] = 0
            (self.evidence / "logs" / f"{name}.exit").write_text("0\n", encoding="utf-8")
            print(f"Gate passed: {name}", flush=True)
            return True
        except GateFailure as error:
            suite_record = self.suite_records.get(error.native_suite, {}) if error.native_suite else {}
            same_command_failure = (
                name == f"execute_{error.native_suite}"
                and error.native_suite is not None
                and self.first_failure is not None
                and self.first_failure.get("gate") == name
                and self.first_failure.get("exitCode") == error.exit_code
                and suite_record.get("commandState") == "terminal"
                and suite_record.get("commandExitCode") == error.exit_code
                and error.failure_kind != "evidence_invalid"
            )
            if (same_command_failure and self.first_failure.get("failureKind") == "command_failure"
                    and error.failure_kind in {"test_failure", "unexpected_skip"}):
                self.first_failure["failureKind"] = error.failure_kind
                self.first_failure["message"] = str(error)
            elif self.first_failure is not None and not same_command_failure:
                self._record_secondary_failure(name, error)
            failure_kind = error.failure_kind or classify_failure(
                log_path.read_text(encoding="utf-8", errors="replace")
            )
            if failure_kind == "disk_exhaustion":
                self._release_failure_reserve()
            with log_path.open("a", encoding="utf-8") as output:
                output.write(f"\nRUNNER FAILURE: {error}\n")
            record["status"] = "failed"
            record["exitCode"] = error.exit_code
            record["failureKind"] = failure_kind
            record["failure"] = str(error)
            (self.evidence / "logs" / f"{name}.exit").write_text(
                f"{error.exit_code}\n", encoding="utf-8"
            )
            if self.first_failure is None:
                self.first_failure = {
                    "gate": name,
                    "exitCode": error.exit_code,
                    "failureKind": record["failureKind"],
                    "message": str(error),
                }
            print(f"Gate failed: {name} ({record['failureKind']}, exit {error.exit_code})", flush=True)
            return False
        except VerificationError as error:
            self._record_secondary_failure(name, error)
            with log_path.open("a", encoding="utf-8") as output:
                output.write(f"\nVERIFICATION ERROR: {error}\n")
            record["status"] = "failed"
            record["exitCode"] = 2
            record["failureKind"] = "incomplete"
            record["failure"] = str(error)
            (self.evidence / "logs" / f"{name}.exit").write_text("2\n", encoding="utf-8")
            if self.first_failure is None:
                self.first_failure = {
                    "gate": name,
                    "exitCode": 2,
                    "failureKind": "incomplete",
                    "message": str(error),
                }
            print(f"Gate failed: {name} (incomplete, exit 2)", flush=True)
            return False
        except Exception as error:  # evidence must survive unexpected runner errors
            self._record_secondary_failure(name, error)
            disk_full = isinstance(error, OSError) and error.errno == errno.ENOSPC
            if disk_full:
                self._release_failure_reserve()
            with log_path.open("a", encoding="utf-8") as output:
                output.write(f"\nRUNNER ERROR: {type(error).__name__}: {error}\n")
            record["status"] = "failed"
            record["exitCode"] = errno.ENOSPC if disk_full else 2
            record["failureKind"] = "disk_exhaustion" if disk_full else "runner_error"
            record["failure"] = f"{type(error).__name__}: {error}"
            (self.evidence / "logs" / f"{name}.exit").write_text(f"{record['exitCode']}\n", encoding="utf-8")
            if self.first_failure is None:
                self.first_failure = {
                    "gate": name,
                    "exitCode": record["exitCode"],
                    "failureKind": record["failureKind"],
                    "message": record["failure"],
                }
            print(f"Gate failed: {name} ({record['failureKind']}): {error}", flush=True)
            return False
        finally:
            record["finishedAt"] = utc_now()
            self._write_manifest()

    def _require_process(self, args: list[str], log: Path, env: dict | None = None) -> None:
        code = self._run_process(args, log, env)
        if code:
            raise GateFailure(f"Command failed with exit status {code}: {args[0]}", code)

    def _preflight(self, log: Path) -> None:
        self._validate_root()
        if self.configuration_error:
            raise GateFailure(self.configuration_error, 2, "suite_configuration")
        for executable in ("/usr/bin/xcodebuild", "/usr/bin/xcrun", "/usr/bin/sandbox-exec", "/usr/bin/git"):
            if not Path(executable).is_file():
                raise GateFailure(f"Required macOS verification tool is missing: {executable}", 2, "infrastructure_unavailable")
        for helper in (PIPELINE_RUNNER, NETWORK_DENIED_RUNNER, NETWORK_DENIED_XCTEST_RUNNER):
            if not helper.is_file() or not os.access(helper, os.X_OK):
                raise GateFailure(f"Required verification helper is missing or not executable: {helper}", 2)
        try:
            self._resolve_simulator(log)
        except VerificationError as error:
            raise GateFailure(str(error), 2, "infrastructure_unavailable") from error
        for suite in self.configuration["suites"]:
            self.suite_records[suite["name"]] = verify_scheme_and_target_membership(REPOSITORY_ROOT, suite)
        self._verify_python_regression_tests(log)

    def _verify_python_regression_tests(self, log: Path) -> None:
        workflow_identity = getattr(self, "_workflow_identity", None)
        identity_is_complete = getattr(self, "_workflow_identity_is_complete", None)
        if (
            callable(workflow_identity)
            and callable(identity_is_complete)
            and identity_is_complete(workflow_identity())
        ):
            outcome = os.environ.get("PIKADEX_PYTHON_TEST_STEP_OUTCOME")
            with log.open("a", encoding="utf-8") as output:
                output.write(f"Hosted Python verifier test step outcome: {outcome or 'missing'}\n")
                output.write("Modules: " + ", ".join(PYTHON_REGRESSION_TEST_MODULES) + "\n")
            if outcome != "success":
                raise GateFailure(
                    "Hosted Python verifier regression tests did not report success",
                    2,
                    "python_test_step",
                )
            return

        command = [sys.executable, "-m", "Scripts.run_python_regression_tests"]
        python_environment = os.environ.copy()
        python_environment["PYTHONDONTWRITEBYTECODE"] = "1"
        try:
            result = subprocess.run(
                command,
                cwd=REPOSITORY_ROOT,
                env=python_environment,
                capture_output=True,
                text=True,
                check=False,
                timeout=900,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            outcome = "timed_out" if isinstance(error, subprocess.TimeoutExpired) else "launch_error"
            with log.open("a", encoding="utf-8") as output:
                output.write(f"$ {' '.join(command)}\n{type(error).__name__}: {error}\n")
            raise GateFailure(
                f"Python verifier regression tests could not complete: {type(error).__name__}: {error}",
                2,
                "python_test_execution",
            ) from error
        with log.open("a", encoding="utf-8") as output:
            output.write(f"$ {' '.join(command)}\n")
            output.write(result.stdout)
            output.write(result.stderr)
        if result.returncode:
            raise GateFailure(
                f"Python verifier regression tests exited with status {result.returncode}",
                result.returncode,
                "python_test_failure",
            )

    def _resolve_simulator(self, log: Path) -> None:
        result = subprocess.run(
            ["/usr/bin/xcrun", "simctl", "list", "devices", "available", "--json"],
            capture_output=True, text=True, check=False,
        )
        log.write_text(result.stdout + result.stderr, encoding="utf-8")
        if result.returncode:
            raise VerificationError(f"Unable to list available iOS simulators: {result.stderr.strip()}")
        try:
            document = json.loads(result.stdout)
        except json.JSONDecodeError as error:
            raise VerificationError(f"Simulator inventory is invalid JSON: {error}") from error
        self.simulator_info = resolve_simulator_descriptor(self.simulator_destination_text, document)
        self.simulator_destination = f"platform=iOS Simulator,id={self.simulator_info['identifier']}"

    def _provision_crawler(self, log: Path) -> None:
        pin = json.loads(CRAWLER_PIN.read_text(encoding="utf-8"))
        repository, revision = pin.get("repository"), pin.get("revision")
        if repository != "danielbyon/PikaDexCrawlers" or not re.fullmatch(r"[0-9a-f]{40}", str(revision)):
            raise GateFailure("Crawler source pin is invalid", 2)
        manifest = json.loads(PIPELINE_MANIFEST.read_text(encoding="utf-8"))
        source_inputs = manifest.get("sourceInputs", [])
        sparse_roots = reviewed_input_sparse_roots(source_inputs)
        self.crawler_root.parent.mkdir(parents=True, exist_ok=True)
        if self.crawler_root.exists():
            shutil.rmtree(self.crawler_root)
        self.crawler_root.mkdir()
        git_env = os.environ.copy()
        git_env.update(
            {
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": "/dev/null",
                "GIT_TERMINAL_PROMPT": "0",
            }
        )
        commands = [
            ["/usr/bin/git", "init"],
            ["/usr/bin/git", "remote", "add", "origin", f"https://github.com/{repository}.git"],
            ["/usr/bin/git", "config", "remote.origin.promisor", "true"],
            ["/usr/bin/git", "config", "remote.origin.partialclonefilter", "blob:none"],
            ["/usr/bin/git", "config", "credential.helper", ""],
            ["/usr/bin/git", "sparse-checkout", "init", "--cone"],
            ["/usr/bin/git", "sparse-checkout", "set", *sparse_roots],
            ["/usr/bin/git", "fetch", "--no-tags", "--filter=blob:none", "--depth=1", "origin", revision],
            ["/usr/bin/git", "checkout", "--detach", revision],
        ]
        for command in commands:
            # Git commands run in the isolated crawler checkout, with network enabled only here.
            with log.open("ab") as output:
                output.write(("$ " + " ".join(command) + "\n").encode())
                completed = subprocess.run(
                    command,
                    cwd=self.crawler_root,
                    env=git_env,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    check=False,
                )
            if completed.returncode:
                raise GateFailure(f"Crawler provisioning command failed: {command[1]}", completed.returncode)
        resolved = subprocess.run(
            ["/usr/bin/git", "-C", str(self.crawler_root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        actual_revision = resolved.stdout.strip()
        if resolved.returncode or actual_revision != revision or any(
            not (self.crawler_root / root).is_dir() for root in sparse_roots
        ):
            raise GateFailure("Provisioned crawler checkout does not match the pinned source revision", 2)
        self.provenance["crawler"] = {
            "repository": repository,
            "revisionExpected": revision,
            "revisionObserved": actual_revision,
            "checkoutRelativeToWorkRoot": "PikaDexCrawlers",
            "sparseCheckoutRoots": sparse_roots,
            "networkProvisioning": "permitted; exact detached commit and manifest-derived sparse checkout",
        }
        reviewed_inputs = []
        for item in source_inputs:
            source_path = str(item["path"])
            if source_path.startswith("Crawlers/"):
                path = self.crawler_root / source_path[len("Crawlers/"):]
                source_repository = repository
                source_revision = actual_revision
            else:
                path = REPOSITORY_ROOT / source_path
                source_repository = "danielbyon/PikaDex"
                source_revision = self.provenance["source"]["head"]
            if not path.is_file():
                raise GateFailure(f"Reviewed source input is missing: {item['path']}", 2)
            observed_hash = sha256_file(path)
            if observed_hash != item.get("sha256"):
                raise GateFailure(f"Reviewed source input hash mismatch: {item['path']}", 2)
            reviewed_inputs.append({
                "path": item["path"],
                "sha256": observed_hash,
                "sourceRepository": source_repository,
                "sourceRevision": source_revision,
            })
        if len(reviewed_inputs) != 69:
            raise GateFailure(f"Expected 69 reviewed source inputs, observed {len(reviewed_inputs)}", 2)
        self.provenance["reviewedInputs"] = {
            "count": len(reviewed_inputs),
            "manifestSha256": sha256_file(PIPELINE_MANIFEST),
            "inputs": reviewed_inputs,
        }
        atomic_json(self.evidence / "provenance.json", self.provenance)

    def _observe_toolchain(self, log: Path) -> dict[str, str]:
        values = {
            "pythonVersion": ".".join(str(part) for part in sys.version_info[:3]),
        }
        commands = {
            "xcode": ["/usr/bin/xcodebuild", "-version"],
            "swift": ["/usr/bin/swift", "--version"],
            "iOSSimulatorSDK": ["/usr/bin/xcrun", "--sdk", "iphonesimulator", "--show-sdk-version"],
            "macOSSDK": ["/usr/bin/xcrun", "--sdk", "macosx", "--show-sdk-version"],
            "macOSSDKBuild": ["/usr/bin/xcrun", "--sdk", "macosx", "--show-sdk-build-version"],
            "macOS": ["/usr/bin/sw_vers", "-productVersion"],
            "macOSBuild": ["/usr/bin/sw_vers", "-buildVersion"],
            "architecture": ["/usr/bin/uname", "-m"],
        }
        with log.open("a", encoding="utf-8") as output:
            output.write(f"Python interpreter version: {values['pythonVersion']}\n")
        for name, command in commands.items():
            result = subprocess.run(command, capture_output=True, text=True, check=False)
            with log.open("a", encoding="utf-8") as output:
                output.write("$ " + " ".join(command) + "\n")
                output.write(result.stdout)
                output.write(result.stderr)
            if result.returncode:
                raise GateFailure(f"Could not record {name} toolchain version", result.returncode)
            values[name] = result.stdout.strip()
        return values

    def _capture_toolchain(self, log: Path) -> None:
        values = self._observe_toolchain(log)
        values["simulator"] = self.simulator_info
        atomic_json(self.evidence / "toolchain.json", values)
        self.provenance["toolchainPath"] = "toolchain.json"
        self._write_manifest()

    def _package_provision(self, log: Path) -> None:
        env = os.environ.copy()
        env.update(
            {
                "PIKADEX_PIPELINE_BUILD_ROOT": str(self.work),
                "PIKADEX_CRAWLERS_ROOT": str(self.crawler_root),
            }
        )
        self._require_process([str(PIPELINE_RUNNER), "prepare-tools", *self.macro_validation_flags], log, env)
        workspace_lock = PROJECT_PATH / "project.xcworkspace" / "xcshareddata" / "swiftpm" / "Package.resolved"
        if not workspace_lock.is_file() or sha256_file(workspace_lock) != self.initial_lock_sha:
            raise GateFailure("Xcode package lock is missing or differs from the pinned lock after provisioning", 2)
        self.provenance["packageLock"].update(
            {"workspaceLockSha256": sha256_file(workspace_lock), "resolution": "pinned lock only"}
        )
        atomic_json(self.evidence / "provenance.json", self.provenance)

    def _network_probe(self, log: Path) -> None:
        probe = (
            "import errno,socket,sys; s=socket.socket(); "
            "\ntry: s.connect(('127.0.0.1',9))\n"
            "except OSError as e: sys.exit(0 if e.errno==errno.EPERM else 3)\n"
            "else: sys.exit(4)"
        )
        code = self._run_process([str(NETWORK_DENIED_RUNNER), "/usr/bin/python3", "-c", probe], log)
        if code:
            raise GateFailure(
                "Network-denial probe did not receive EPERM from a loopback connection attempt",
                code,
                "network_isolation_failure",
            )
        with log.open("a", encoding="utf-8") as output:
            output.write("Network-denial probe received EPERM from a loopback connection attempt.\n")
        self.provenance["networkBoundaries"] = {
            "crawlerCheckout": "network permitted for pinned provisioning only",
            "SwiftPackageProvisioning": "network permitted during prepare-tools; versions constrained by the canonical Package.resolved",
            "catalogVerify": "run through Scripts/run-with-network-denied",
            "DatabasePipelineTests": "Xcode builds use pinned package resolution; the actual xctest process runs through run-xctest-bundle-with-network-denied",
            "sandboxProbe": "loopback connect denied with EPERM",
            "simulatorSuites": "xcodebuild package resolution disabled; simulator runtime remains managed by CoreSimulator",
        }
        atomic_json(self.evidence / "provenance.json", self.provenance)

    def _catalog_verify(self, log: Path) -> None:
        self._select_legacy_catalog(log)
        self._verify_pokemon_reference(log)

    def _select_legacy_catalog(self, log: Path) -> None:
        env = os.environ.copy()
        env.update(
            {
                "PIKADEX_PIPELINE_BUILD_ROOT": str(self.work),
                "PIKADEX_CRAWLERS_ROOT": str(self.crawler_root),
            }
        )
        code = self._run_process(
            [str(PIPELINE_RUNNER), "verify", "--output-dir", str(self.pipeline_output)], log, env
        )
        self.provenance["pipelineReports"] = self._collect_pipeline_reports()
        atomic_json(self.evidence / "provenance.json", self.provenance)
        if code:
            raise GateFailure(
                f"Offline catalog verification exited with status {code}",
                code,
                classify_failure(log.read_text(encoding="utf-8", errors="replace")),
            )
        required_reports = {"preflight.json", "preflight.txt", "validation.json", "validation.txt"}
        observed_reports = {Path(report).name for report in self.provenance["pipelineReports"]}
        if required_reports - observed_reports:
            raise GateFailure(
                f"Catalog verification did not produce all expected validation reports: {sorted(required_reports - observed_reports)}",
                2,
                "incomplete",
            )
        if not self.candidate.is_file() or self.candidate.is_symlink() or self.candidate.stat().st_size == 0:
            raise GateFailure("Offline catalog verification did not produce a nonempty candidate database", 2)
        self.provenance["candidateDatabase"] = {
            "pathRelativeToWorkRoot": "PipelineOutput/candidate/Pokedex.sqlite",
            "sha256": sha256_file(self.candidate),
            "bytes": self.candidate.stat().st_size,
            "generationMode": "verify; candidate not installed",
        }
        atomic_json(self.evidence / "provenance.json", self.provenance)

    @property
    def reference_output(self) -> Path:
        return self.work / "NativePokemonVerification"

    @staticmethod
    def _require_database_closed(database: Path) -> None:
        try:
            result = subprocess.run(
                ["/usr/sbin/lsof", "-t", str(database)], capture_output=True, text=True, check=False
            )
        except OSError as error:
            raise GateFailure(f"Could not confirm that the database is closed: {error}", 2, "infrastructure_unavailable") from error
        if result.returncode == 0 and result.stdout.strip():
            raise GateFailure(f"Database is still open: {database}", 2, "candidate_binding")
        if result.returncode != 1 or result.stdout or result.stderr:
            raise GateFailure(f"Could not confirm that the database is closed: {database}", 2, "infrastructure_unavailable")

    def _reference_artifacts(self) -> dict:
        """Identify both catalog files and their qualification records."""
        database = self.reference_output / "PokemonReference.sqlite"
        report = self.reference_output / "verification.json"
        pair_descriptor = self.reference_output / "CatalogPair.json"
        pair_validation = self.reference_output / "pair-validation.json"
        output_info = self.reference_output.lstat()
        if (not stat.S_ISDIR(output_info.st_mode) or output_info.st_uid != os.getuid()
                or output_info.st_mode & 0o022):
            raise GateFailure("Unsafe Pokémon reference verification directory", 2, "candidate_binding")
        expected_outputs = {database.name, report.name, pair_descriptor.name, pair_validation.name}
        if self.reference_output == self.candidate.parent:
            expected_outputs.add(self.candidate.name)
        if set(entry.name for entry in self.reference_output.iterdir()) != expected_outputs:
            raise GateFailure("Incomplete or unexpected Pokémon reference verification output", 2, "candidate_binding")
        artifacts = {}
        for key, path, root in (
            ("database", database, self.work),
            ("report", report, self.work),
            ("pairDescriptor", pair_descriptor, self.work),
            ("pairValidation", pair_validation, self.work),
            ("baseline", REFERENCE_BASELINE, REPOSITORY_ROOT),
            ("moveBaseline", companion_path(REFERENCE_BASELINE), REPOSITORY_ROOT),
        ):
            if path.resolve() != root.resolve() / path.relative_to(root):
                raise GateFailure(f"Unsafe Pokémon reference artifact path: {path}", 2, "candidate_binding")
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size == 0
                    or info.st_uid != os.getuid() or info.st_mode & 0o022):
                raise GateFailure(f"Missing or unsafe Pokémon reference artifact: {path}", 2, "candidate_binding")
            artifacts[key] = {"sha256": sha256_file(path), "bytes": info.st_size}
        if any(os.path.lexists(str(database) + suffix) for suffix in DATABASE_SIDECARS):
            raise GateFailure("Pokémon reference catalog has an unexpected SQLite sidecar", 2, "candidate_binding")
        self._require_database_closed(database)
        try:
            descriptor = json.loads(pair_descriptor.read_bytes())
            validation = json.loads(pair_validation.read_bytes())
            report_value = json.loads(report.read_bytes())
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise GateFailure(f"Catalog pair evidence is unreadable: {error}", 2, "incomplete") from error

        descriptor_keys = {"format", "schemaVersion", "generationID", "inputIdentity", "artifacts"}
        if not isinstance(descriptor, dict) or set(descriptor) != descriptor_keys:
            raise GateFailure("Catalog pair descriptor has an unsupported or incomplete shape", 2, "candidate_binding")
        pair_id = descriptor.get("generationID")
        input_identity = json.loads(REFERENCE_BASELINE.read_bytes())["inputIdentitySHA256"]
        pair_artifacts = descriptor.get("artifacts")
        if (
            descriptor.get("format") != "PokedexCatalogPair"
            or type(descriptor.get("schemaVersion")) is not int
            or descriptor.get("schemaVersion") != 1
            or not isinstance(pair_id, str)
            or not pair_id
            or descriptor.get("inputIdentity") != input_identity
            or not isinstance(pair_artifacts, dict)
            or set(pair_artifacts) != {"legacy", "native"}
        ):
            raise GateFailure("Catalog pair descriptor has an unsupported or incomplete identity", 2, "candidate_binding")

        legacy = pair_artifacts["legacy"]
        native = pair_artifacts["native"]
        legacy_hash = self._require_validated_candidate_hash()
        legacy_keys = {"fileName", "format", "sha256", "bytes", "generationID"}
        native_keys = legacy_keys | {"schemaVersion", "scope"}
        if (
            not isinstance(legacy, dict)
            or set(legacy) != legacy_keys
            or legacy.get("fileName") != "Pokedex.sqlite"
            or legacy.get("format") != "CoreData"
            or legacy.get("generationID") != pair_id
            or legacy.get("sha256") != legacy_hash
            or legacy.get("bytes") != self.candidate.stat().st_size
            or not isinstance(native, dict)
            or set(native) != native_keys
            or native.get("fileName") != "PokemonReference.sqlite"
            or native.get("format") != "PokemonReference"
            or native.get("generationID") != pair_id
            or native.get("sha256") != artifacts["database"]["sha256"]
            or native.get("bytes") != artifacts["database"]["bytes"]
            or native.get("scope") != catalog_scope()["scope"]
            or type(native.get("schemaVersion")) is not int
            or native.get("schemaVersion") <= 0
            or not isinstance(legacy.get("sha256"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", legacy["sha256"])
            or type(legacy.get("bytes")) is not int
            or legacy["bytes"] <= 0
            or not isinstance(native.get("sha256"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", native["sha256"])
            or type(native.get("bytes")) is not int
            or native["bytes"] <= 0
        ):
            raise GateFailure("Catalog pair descriptor does not bind the validated files", 2, "candidate_binding")

        pair_validation_inputs = report_value.get("pairValidationInputs") if isinstance(report_value, dict) else None
        if not isinstance(pair_validation_inputs, dict) or set(pair_validation_inputs) != {"legacy", "native"}:
            raise GateFailure("Reference report has no complete pair validation inputs", 2, "incomplete")
        expected_validation = {
            "schemaVersion": 1,
            "status": "passed",
            "generationID": pair_id,
            "inputIdentity": input_identity,
            "pairDescriptorSha256": artifacts["pairDescriptor"]["sha256"],
            "legacyValidationSha256": hashlib.sha256(
                reference_json_bytes(pair_validation_inputs["legacy"])
            ).hexdigest(),
            "nativeValidationSha256": hashlib.sha256(
                reference_json_bytes(pair_validation_inputs["native"])
            ).hexdigest(),
            "semanticReportSha256": artifacts["report"]["sha256"],
        }
        if validation != expected_validation:
            raise GateFailure("Pair validation evidence differs from the fresh semantic report", 2, "candidate_binding")
        report_pair = report_value.get("catalogPair") if isinstance(report_value, dict) else None
        descriptor_digest = artifacts["pairDescriptor"]["sha256"]
        if report_pair != {
            "generationID": pair_id,
            "inputIdentity": input_identity,
            "descriptorSha256": descriptor_digest,
        }:
            raise GateFailure("Reference report does not identify the validated catalog pair", 2, "candidate_binding")

        with contextlib.closing(sqlite3.connect(database.as_uri() + "?mode=ro&immutable=1", uri=True)) as connection:
            schema = native_schema(connection, input_identity, pair_id)
            artifacts["database"]["schemaFingerprint"] = hashlib.sha256(schema).hexdigest()
            metadata = connection.execute(
                "SELECT generationID FROM catalogMetadata WHERE format = ? AND inputIdentity = ?",
                ("PokemonReference", input_identity),
            ).fetchall()
            if metadata != [(pair_id,)]:
                raise GateFailure("Native catalog metadata does not match the pair generation", 2, "candidate_binding")
        artifacts["pair"] = {
            "generationID": pair_id,
            "inputIdentity": input_identity,
            "descriptorSha256": descriptor_digest,
            "validationEvidenceSha256": artifacts["pairValidation"]["sha256"],
            "legacySha256": legacy_hash,
            "nativeSha256": artifacts["database"]["sha256"],
        }
        return artifacts

    def _bound_reference(self, legacy_hash: str) -> dict:
        record = self.provenance.get("pokemonReference", {})
        retained = self.evidence / "reports/pokemon-reference/verification.json"
        try:
            artifacts = self._reference_artifacts()
            if (retained.resolve() != self.evidence.resolve() / retained.relative_to(self.evidence)
                    or not retained.is_file() or sha256_file(retained) != artifacts["report"]["sha256"]):
                raise GateFailure("Retained Pokémon reference report changed", 2, "candidate_binding")
            retained_artifacts = record.get("retainedArtifacts")
            expected_retained = {
                "report": "reports/pokemon-reference/verification.json",
                "pairDescriptor": "reports/pokemon-reference/CatalogPair.json",
                "pairValidation": "reports/pokemon-reference/pair-validation.json",
            }
            if retained_artifacts != expected_retained:
                raise GateFailure("Retained catalog pair evidence inventory changed", 2, "candidate_binding")
            for key in ("pairDescriptor", "pairValidation"):
                relative = Path(retained_artifacts[key])
                retained_path = self.evidence / relative
                information = retained_path.lstat()
                if (
                    retained_path.resolve() != self.evidence.resolve() / relative
                    or not stat.S_ISREG(information.st_mode)
                    or information.st_nlink != 1
                    or information.st_uid != os.getuid()
                    or information.st_mode & 0o022
                    or sha256_file(retained_path) != artifacts[key]["sha256"]
                ):
                    raise GateFailure(f"Retained catalog pair evidence changed: {relative.name}", 2, "candidate_binding")
            self._require_reference_report(json.loads(retained.read_bytes()), legacy_hash, artifacts)
        except (AttributeError, OSError, KeyError, TypeError, ValueError, sqlite3.Error) as error:
            raise GateFailure(f"Could not verify Pokémon reference artifacts: {error}", 2, "candidate_binding") from error
        current = {
            **catalog_scope(), "legacySha256": legacy_hash,
            "artifacts": artifacts,
            "retainedReport": retained.relative_to(self.evidence).as_posix(),
            "retainedArtifacts": retained_artifacts,
        }
        if current != record:
            raise GateFailure("Pokémon reference artifacts changed after verification", 2, "candidate_binding")
        return current

    def _retain_reference_report(self, path: Path, relative: Path) -> Path:
        destination = self.evidence / "reports/pokemon-reference" / relative
        if (path.resolve() != self.work.resolve() / path.relative_to(self.work)
                or destination.parent.resolve() != self.evidence.resolve() / destination.parent.relative_to(self.evidence)):
            raise GateFailure(f"Unsafe Pokémon reference evidence path: {relative}", 2, "candidate_binding")
        information = path.lstat()
        if (not stat.S_ISREG(information.st_mode) or information.st_nlink != 1 or information.st_uid != os.getuid()
                or information.st_mode & 0o022):
            raise GateFailure(f"Unsafe Pokémon reference evidence file: {relative}", 2, "candidate_binding")
        destination.parent.mkdir(parents=True, exist_ok=True)
        with path.open("rb") as source, destination.open("xb") as output:
            shutil.copyfileobj(source, output)
        return destination

    @staticmethod
    def _require_move_report(result, baseline, legacy_sha, artifacts):
        """Verify both observed projections, finding multisets and typed reads against the frozen companion."""
        expanded = result.get("moveReference") if isinstance(result, dict) else None
        expected = baseline["manifest"]["metrics"]
        if (not isinstance(expanded, dict) or expanded.get("scope") != ",".join(baseline["definition"]["families"])
                or expanded.get("projectionVersion") != 2
                or expanded.get("baselineManifestSHA256") != artifacts["moveBaseline"]["sha256"]
                or reference_json_bytes(expanded.get("expected")) != reference_json_bytes(expected)):
            raise GateFailure("Missing or incompatible frozen move expectations", 2, "candidate_binding")
        for side in ("legacy", "native"):
            observed = expanded.get(side)
            if (not isinstance(observed, dict) or observed.get("differences") != []
                    or reference_json_bytes(observed.get("projection")) != reference_json_bytes(expected)):
                raise GateFailure(f"Incomplete {side} move projection in the reference report", 2, "candidate_binding")
            entries = [entry for entry in baseline["findings"]["entries"] if side == "legacy" or entry["scope"] == "projected"]
            count = sum(entry["occurrences"] for entry in entries)
            findings = expanded.get("findings")
            findings = findings.get(side) if isinstance(findings, dict) else None
            if (not isinstance(findings, dict) or findings.get("scope") != ("fullLegacy" if side == "legacy" else "projected")
                    or findings.get("expectedOccurrences") != count or findings.get("observedOccurrences") != count
                    or findings.get("changes") != [] or not isinstance(findings.get("observedEntries"), list)
                    or sorted(map(reference_json_bytes, findings["observedEntries"])) != sorted(map(reference_json_bytes, entries))):
                raise GateFailure(f"Incomplete {side} move findings in the reference report", 2, "candidate_binding")
        typed = expanded.get("typedReads")
        try:
            verify_typed_fixture(typed, baseline["typedReads"])
        except (KeyError, TypeError, ValueError) as error:
            raise GateFailure(f"Incomplete typed move reference reads: {error}", 2, "candidate_binding") from error
        if expanded.get("typedReadBinding") != move_typed_binding(typed, legacy_sha, artifacts["database"]["sha256"]):
            raise GateFailure("Typed move reads do not identify both catalogs and the frozen companion", 2, "candidate_binding")

    def _require_reference_report(self, result, legacy_hash, artifacts):
        """Validate the retained receipt against the current artifacts at selection and handoff."""
        baseline = load_baseline(REFERENCE_BASELINE)
        frozen, original = baseline["manifest"], baseline["original"]
        moves = load_move_baseline(companion_path(REFERENCE_BASELINE), baseline)
        coexistence = load_coexistence_baseline(
            coexistence_companion_path(REFERENCE_BASELINE), baseline, moves
        )
        if not isinstance(result, dict) or result.get("passed") is not True or result.get("scope") != REFERENCE_SCOPE:
            raise GateFailure("Pokémon reference verification report lacks a passing scoped result", 2, "candidate_binding")
        if (any(reference_json_bytes(result.get(k)) != reference_json_bytes(v) for k, v in catalog_scope().items())
                or any(result.get(k) != frozen[k] for k in ("inputIdentitySHA256", "originalCommit", "crawlerRevision"))):
            raise GateFailure("Incorrect reference catalog scope, exclusions or provenance", 2, "candidate_binding")
        pair = artifacts.get("pair")
        if not isinstance(pair, dict) or result.get("catalogPair") != {
            "generationID": pair.get("generationID"),
            "inputIdentity": pair.get("inputIdentity"),
            "descriptorSha256": pair.get("descriptorSha256"),
        }:
            raise GateFailure("Reference report does not bind the validated catalog pair", 2, "candidate_binding")
        previous = result.get("originalProjection")
        if (not isinstance(previous, dict) or previous.get("scope") != ",".join(baseline["definition"]["families"])
                or previous.get("projectionVersion") != frozen["projectionVersion"]
                or previous.get("baselineManifestSHA256") != artifacts["baseline"]["sha256"]
                or previous.get("exclusions") != baseline["definition"]["exclusions"]):
            raise GateFailure("Incorrect original reference projection identity", 2, "candidate_binding")
        legacy_report = result.get("legacy")
        legacy_model = {key: original[key] for key in ("modelFingerprint", "semanticDigest", "rowCounts", "schemaVersion")}
        if (not isinstance(legacy_report, dict) or legacy_report.get("expected") != legacy_model
                or legacy_report.get("snapshotSchemaVersion") != legacy_model["schemaVersion"]
                or any(legacy_report.get(key) != legacy_model[key] for key in ("modelFingerprint", "semanticDigest", "rowCounts"))):
            raise GateFailure("Missing or incompatible legacy catalog schema evidence", 2, "candidate_binding")
        expected = {
            "legacy": {"sha256": legacy_hash, "bytes": self.candidate.stat().st_size},
            "native": artifacts["database"],
        }
        for key, identity in expected.items():
            reported = result.get(key)
            if not isinstance(reported, dict) or any(reported.get(k) != v for k, v in identity.items()):
                raise GateFailure(f"Pokémon reference report does not identify the verified {key} file", 2, "candidate_binding")
            observed = previous.get(key)
            projection = observed.get("projection") if isinstance(observed, dict) else None
            findings = previous.get("findings")
            side_findings = findings.get(key) if isinstance(findings, dict) else None
            expected_occurrences = sum(
                item["occurrences"] for item in baseline["findings"]["entries"]
                if key == "legacy" or item["scope"] == "projected"
            )
            if (not isinstance(projection, dict) or observed.get("differences") != []
                    or any(projection.get(level) != frozen[level] for level in ("total", "byFamily", "byDataset", "byFamilyAndDataset"))
                    or not isinstance(side_findings, dict)
                    or side_findings.get("expectedOccurrences") != expected_occurrences
                    or side_findings.get("observedOccurrences") != expected_occurrences
                    or side_findings.get("changes") != []):
                raise GateFailure(f"Incomplete {key} projection or findings in the reference report", 2, "candidate_binding")
        self._require_move_report(result, moves, legacy_hash, artifacts)
        self._require_coexistence_report(
            result, coexistence, legacy_hash, artifacts["database"]["sha256"]
        )
        typed = previous.get("typedReads")
        try:
            verify_typed_fixture(typed, baseline["typedReads"])
        except (AttributeError, IndexError, KeyError, TypeError, ValueError) as error:
            raise GateFailure(f"Incomplete typed Pokémon reference reads: {error}", 2, "candidate_binding") from error
        binding = {
            "legacySHA256": legacy_hash, "nativeSHA256": artifacts["database"]["sha256"],
            "valuesSHA256": hashlib.sha256(reference_json_bytes(typed)).hexdigest(),
        }
        if previous.get("typedReadBinding") != binding:
            raise GateFailure("Typed Pokémon reference reads are not bound to the verified catalogs", 2, "candidate_binding")

    @staticmethod
    def _require_coexistence_report(result: dict, baseline: dict, legacy_sha: str, native_sha: str) -> None:
        """Match both six-family pair projections and finding multisets to the frozen companion."""
        section = result.get("catalogCoexistence")
        manifest = baseline["manifest"]
        expected_projection = manifest.get("metrics")
        expected_scope = ",".join(baseline["definition"]["families"])
        if (
            not isinstance(section, dict)
            or section.get("scope") != expected_scope
            or section.get("projectionVersion") != manifest.get("projectionVersion")
            or section.get("baselineManifestSHA256") != FROZEN_CATALOG_COEXISTENCE_MANIFEST
            or reference_json_bytes(section.get("expected")) != reference_json_bytes(expected_projection)
        ):
            raise GateFailure("Missing or incompatible frozen catalog-coexistence expectations", 2, "candidate_binding")

        expected_entries = baseline["findings"]["entries"]
        for side in ("legacy", "native"):
            observed = section.get(side)
            if (
                not isinstance(observed, dict)
                or observed.get("differences") != []
                or reference_json_bytes(observed.get("projection")) != reference_json_bytes(expected_projection)
            ):
                raise GateFailure(f"Incomplete {side} catalog-coexistence projection", 2, "candidate_binding")
            expected_side_entries = [entry for entry in expected_entries if entry["scope"] == "projected"]
            side_findings = section.get("findings", {}).get(side)
            if (
                not isinstance(side_findings, dict)
                or side_findings.get("scope") != "projected"
                or side_findings.get("expectedOccurrences")
                != sum(entry["occurrences"] for entry in expected_side_entries)
                or side_findings.get("observedOccurrences")
                != sum(entry["occurrences"] for entry in expected_side_entries)
                or side_findings.get("changes") != []
                or not isinstance(side_findings.get("observedEntries"), list)
                or sorted(map(reference_json_bytes, side_findings["observedEntries"]))
                != sorted(map(reference_json_bytes, expected_side_entries))
            ):
                raise GateFailure(f"Incomplete {side} catalog-coexistence findings", 2, "candidate_binding")

        typed = section.get("typedReads")
        binding = section.get("typedReadBinding")
        expected_binding = {
            "legacySHA256": legacy_sha,
            "nativeSHA256": native_sha,
            "valuesSHA256": hashlib.sha256(reference_json_bytes(typed)).hexdigest()
            if isinstance(typed, dict) else None,
        }
        if (
            not isinstance(typed, dict)
            or set(typed) != COEXISTENCE_TYPED_READBACK_FIELDS
            or binding != expected_binding
        ):
            raise GateFailure("Coexistence typed readback is not bound to the verified catalogs", 2, "candidate_binding")

    def _verify_pokemon_reference(self, log: Path, *, native_database: Path | None = None) -> None:
        """Run offline semantic verification, optionally reusing an exact cached native artifact."""
        if self.work.is_symlink() or os.path.lexists(self.reference_output):
            raise GateFailure("Pokémon reference verification requires fresh owned output", 2, "candidate_binding")
        legacy_hash = self._require_validated_candidate_hash()
        if REFERENCE_BASELINE.is_symlink() or not REFERENCE_BASELINE.is_file():
            raise GateFailure("The frozen Pokémon reference projection manifest is missing or unsafe", 2, "input_drift")
        baseline_hash = sha256_file(REFERENCE_BASELINE)
        environment = dict(os.environ, PIKADEX_PIPELINE_BUILD_ROOT=str(self.work), PIKADEX_CRAWLERS_ROOT=str(self.crawler_root))
        command = [
            str(PIPELINE_RUNNER), "verify-pokemon-reference",
            "--legacy-database", str(self.candidate),
            "--baseline-manifest", str(REFERENCE_BASELINE),
            "--output-dir", str(self.reference_output),
        ]
        if native_database is not None:
            command.extend(("--native-database", str(native_database)))
        code = self._run_process(command, log, environment)
        report = self.reference_output / "verification.json"
        retained = self.evidence / "reports/pokemon-reference/verification.json"
        if os.path.lexists(report):
            self._retain_reference_report(report, Path("verification.json"))
        if code:
            for name in (
                "inspect-legacy-reference.log", "generate-native-reference.log", "verify-native-reference.log",
                "stages/preflight.json",
                "stages/validation.json", "stages/typed-reads.json", "stages/coexistence-typed-reads.json",
                "stages/typed-error.json",
                "stages/legacy-native-differences.jsonl", "stages/move-legacy-native-differences.jsonl",
                "stages/move-typed-reads.json",
            ):
                relative = Path("diagnostics") / name
                path = self.reference_output / relative
                if os.path.lexists(path):
                    self._retain_reference_report(path, relative)
            for name in ("CatalogPair.json", "pair-validation.json"):
                path = self.reference_output / name
                if os.path.lexists(path):
                    self._retain_reference_report(path, Path(name))
            coexistence_stages = self.reference_output / "diagnostics" / "stages"
            if coexistence_stages.is_dir() and not coexistence_stages.is_symlink():
                for path in sorted(coexistence_stages.glob("*coexistence*.jsonl")):
                    if path.is_file() and not path.is_symlink():
                        relative = Path("diagnostics") / "stages" / path.name
                        self._retain_reference_report(path, relative)
            raise GateFailure(f"Offline Pokémon reference verification exited with status {code}", code)
        try:
            artifacts = self._reference_artifacts()
            retained_artifacts = {"report": retained.relative_to(self.evidence).as_posix()}
            for key, name in (("pairDescriptor", "CatalogPair.json"), ("pairValidation", "pair-validation.json")):
                retained_path = self._retain_reference_report(self.reference_output / name, Path(name))
                if sha256_file(retained_path) != artifacts[key]["sha256"]:
                    raise GateFailure(f"Retained catalog pair evidence changed: {name}", 2, "candidate_binding")
                retained_artifacts[key] = retained_path.relative_to(self.evidence).as_posix()
            result = json.loads(retained.read_bytes())
            self._require_reference_report(result, legacy_hash, artifacts)
        except (OSError, KeyError, TypeError, ValueError, sqlite3.Error) as error:
            raise GateFailure(f"Incomplete Pokémon reference verification: {error}", 2, "incomplete") from error
        if (artifacts["baseline"]["sha256"] != baseline_hash
                or sha256_file(retained) != artifacts["report"]["sha256"] or self._require_validated_candidate_hash() != legacy_hash):
            raise GateFailure("Pokémon reference verification inputs or report changed", 2, "candidate_binding")
        self.provenance["pokemonReference"] = {
            **catalog_scope(), "legacySha256": legacy_hash, "artifacts": artifacts,
            "retainedReport": retained.relative_to(self.evidence).as_posix(),
            "retainedArtifacts": retained_artifacts,
        }
        atomic_json(self.evidence / "provenance.json", self.provenance)

    def _collect_pipeline_reports(self) -> list[str]:
        report_root = self.evidence / "reports" / "pipeline"
        reports: list[str] = []
        for name in (
            "preflight.json",
            "preflight.txt",
            "validation.json",
            "validation.txt",
            "cache-candidate-validation.json",
        ):
            path = self.pipeline_output / "reports" / name
            if not path.is_file() or path.is_symlink():
                continue
            destination = report_root / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, destination)
            reports.append(destination.relative_to(self.evidence).as_posix())
        return reports

    def _verify_candidate_binding(self, log: Path) -> None:
        candidate_hash = self._require_validated_candidate_hash()
        self.provenance["candidateDatabase"]["bindingSha256"] = candidate_hash
        source_now = self._snapshot_source_database()
        if source_now != self.source_database_snapshot:
            raise GateFailure("Catalog verification changed the checkout source database or sidecars", 2)
        self.provenance["sourceDatabaseAfterCatalogVerify"] = source_now
        atomic_json(self.evidence / "provenance.json", self.provenance)
        with log.open("a", encoding="utf-8") as output:
            output.write(f"candidate sha256: {candidate_hash}\n")
            output.write("source database and sidecars unchanged after verify\n")

    def _require_validated_candidate_hash(self) -> str:
        """Reject candidate changes after offline validation established its digest."""
        record = self.provenance.get("candidateDatabase", {})
        validated_hash = record.get("sha256")
        if not isinstance(validated_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", validated_hash):
            raise GateFailure("Validated candidate database hash is missing or invalid", 2, "incomplete")
        if not self.candidate.is_file() or self.candidate.is_symlink():
            raise GateFailure("Candidate database disappeared before build binding", 2, "incomplete")
        observed_hash = sha256_file(self.candidate)
        if observed_hash != validated_hash:
            raise GateFailure("Candidate database changed after offline catalog validation", 2, "candidate_binding")
        return validated_hash

    def _xcode_build_args(self, scheme: str, destination: str, action: str) -> list[str]:
        candidate_hash = self.provenance.get("candidateDatabase", {}).get("sha256")
        pair = self._reference_artifacts()["pair"]
        locale = []
        if scheme == "Modules" and action == "test":
            locale = ["-testLanguage", "en", "-testRegion", "US"]
        test_plan = ["-testPlan", scheme + "Native"] if action == "test" else []
        return [
            "/usr/bin/xcodebuild",
            action,
            "-project",
            str(PROJECT_PATH),
            "-scheme",
            scheme,
            "-destination",
            destination,
            *test_plan,
            *locale,
            *XCODE_OFFLINE_FLAGS,
            *self.macro_validation_flags,
            "-derivedDataPath",
            str(self.derived_data),
            "-parallel-testing-enabled",
            "NO",
            "CODE_SIGNING_ALLOWED=NO",
            f"PIKADEX_GENERATED_DATABASE_PATH={self.candidate}",
            *([f"PIKADEX_GENERATED_DATABASE_SHA256={candidate_hash}"] if candidate_hash else []),
            f"PIKADEX_NATIVE_DATABASE_PATH={self.reference_output / 'PokemonReference.sqlite'}",
            f"PIKADEX_NATIVE_DATABASE_SHA256={pair['nativeSha256']}",
            f"PIKADEX_CATALOG_PAIR_DESCRIPTOR_PATH={self.reference_output / 'CatalogPair.json'}",
            f"PIKADEX_CATALOG_PAIR_DESCRIPTOR_SHA256={pair['descriptorSha256']}",
        ]

    def _app_build(self, log: Path) -> None:
        args = self._xcode_build_args("Pokedex", "generic/platform=iOS Simulator", "build")
        self._require_process(args, log)
        self._verify_packaged_candidate(log, "ios-simulator", require_app_bundle=True)

    @staticmethod
    def _inspect_app_catalog_resources(bundle: Path) -> None:
        framework = bundle / "Frameworks/PokedexCore.framework"
        allowed = {
            framework / "Pokedex.sqlite",
            framework / "PokemonReference.sqlite",
            framework / "CatalogPair.json",
        }
        for resource in allowed:
            if (not resource.is_file() or resource.is_symlink()
                    or resource.resolve() != bundle.resolve() / resource.relative_to(bundle)):
                raise GateFailure(
                    f"The app is missing a regular PokedexCore catalog resource: {resource.name}",
                    2,
                    "candidate_binding",
                )

        descriptor_path = framework / "CatalogPair.json"
        try:
            descriptor_bytes = descriptor_path.read_bytes()
            descriptor = json.loads(descriptor_bytes)
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise GateFailure(f"The packaged catalog pair descriptor is unreadable: {error}", 2, "candidate_binding") from error
        artifacts = descriptor.get("artifacts") if isinstance(descriptor, dict) else None
        generation_id = descriptor.get("generationID") if isinstance(descriptor, dict) else None
        if (
            not isinstance(descriptor, dict)
            or descriptor.get("format") != "PokedexCatalogPair"
            or descriptor.get("schemaVersion") != 1
            or not isinstance(generation_id, str)
            or not generation_id
            or not isinstance(descriptor.get("inputIdentity"), str)
            or not descriptor["inputIdentity"]
            or not isinstance(artifacts, dict)
            or set(artifacts) != {"legacy", "native"}
        ):
            raise GateFailure("The packaged catalog pair descriptor has an invalid identity", 2, "candidate_binding")
        expected = {
            "legacy": (framework / "Pokedex.sqlite", "Pokedex.sqlite", "CoreData"),
            "native": (framework / "PokemonReference.sqlite", "PokemonReference.sqlite", "PokemonReference"),
        }
        for key, (path, file_name, format_name) in expected.items():
            record = artifacts.get(key)
            if (
                not isinstance(record, dict)
                or record.get("fileName") != file_name
                or record.get("format") != format_name
                or record.get("generationID") != generation_id
                or type(record.get("bytes")) is not int
                or record.get("bytes") != path.stat().st_size
                or record.get("sha256") != sha256_file(path)
            ):
                raise GateFailure(f"The packaged {key} catalog differs from CatalogPair.json", 2, "candidate_binding")
        native_record = artifacts["native"]
        if (type(native_record.get("schemaVersion")) is not int or native_record["schemaVersion"] <= 0
                or not isinstance(native_record.get("scope"), str) or not native_record["scope"]):
            raise GateFailure("The packaged native catalog schema identity is incomplete", 2, "candidate_binding")

        for resource in bundle.rglob("*"):
            if resource in allowed:
                continue
            name = resource.name.lower()
            if resource.name == "CatalogPair.json":
                raise GateFailure(f"Unexpected catalog pair descriptor: {resource.relative_to(bundle)}", 2, "candidate_binding")
            if name.endswith((".sqlite", ".sqlite-wal", ".sqlite-shm", ".sqlite-journal")):
                raise GateFailure(f"Unexpected app catalog resource: {resource.relative_to(bundle)}", 2, "candidate_binding")
            if resource.is_file():
                with resource.open("rb") as source:
                    if source.read(16) == b"SQLite format 3\0":
                        raise GateFailure(f"Unexpected SQLite content: {resource.relative_to(bundle)}", 2, "candidate_binding")

    def _verify_packaged_candidate(
        self, log: Path, platform: str, require_app_bundle: bool = False
    ) -> None:
        """Require each packaged catalog file to match the validated pair."""
        products = self.derived_data / "Build" / "Products"
        pair = self._reference_artifacts()["pair"]
        expected_hashes = {
            "Pokedex.sqlite": pair["legacySha256"],
            "PokemonReference.sqlite": pair["nativeSha256"],
            "CatalogPair.json": pair["descriptorSha256"],
        }
        expected_products: dict[str, list[Path]] = {name: [] for name in expected_hashes}
        if products.exists():
            for name in expected_hashes:
                for resource in products.rglob(name):
                    if (resource.is_file() and not resource.is_symlink()
                            and any(parent.name == "PokedexCore.framework" for parent in resource.parents)):
                        product_path = resource.relative_to(products)
                        configuration = product_path.parts[0].lower()
                        if platform == "ios-simulator" and "iphonesimulator" in configuration:
                            expected_products[name].append(resource)
                        elif platform == "macos" and "iphone" not in configuration:
                            expected_products[name].append(resource)
        missing = sorted(name for name, values in expected_products.items() if not values)
        if missing:
            raise GateFailure(f"Missing packaged PokedexCore pair resources for {platform}: {missing}", 2)
        if platform == "ios-simulator":
            bundles = {
                parent for resource in expected_products["Pokedex.sqlite"] for parent in resource.parents
                if parent.suffix == ".app"
            }
            app = products / "Debug-iphonesimulator" / "PikaDex.app"
            if require_app_bundle and app not in bundles:
                raise GateFailure("PikaDex.app does not contain the bundled PokedexCore catalog pair", 2)
            for bundle in sorted(bundles):
                self._inspect_app_catalog_resources(bundle)
            if require_app_bundle:
                self.provenance["packagedExtensions"] = self._packaged_extension_catalogs(app)
        observed = []
        for name, paths in expected_products.items():
            for resource in paths:
                value = sha256_file(resource)
                observed.append({
                    "productPath": resource.relative_to(self.derived_data).as_posix(),
                    "format": name,
                    "sha256": value,
                    "matchesCandidate": value == expected_hashes[name],
                    "generationID": pair["generationID"],
                    "pairDescriptorSha256": pair["descriptorSha256"],
                })
        if not all(item["matchesCandidate"] for item in observed):
            raise GateFailure(f"A packaged PokedexCore catalog pair differs from the verified pair for {platform}", 2)
        catalog_records = {
            item["productPath"]: item
            for item in self.provenance.get("packagedCatalogs", [])
        }
        for item in observed:
            previous = catalog_records.get(item["productPath"], {})
            platforms = set(previous.get("verifiedFor", []))
            platforms.add(platform)
            catalog_records[item["productPath"]] = {
                **item,
                "verifiedFor": sorted(platforms),
            }
        self.provenance["packagedCatalogs"] = [catalog_records[key] for key in sorted(catalog_records)]
        atomic_json(self.evidence / "provenance.json", self.provenance)
        with log.open("a", encoding="utf-8") as output:
            output.write(json.dumps(observed, indent=2) + "\n")

    def _build_for_testing(self, suite: dict, log: Path) -> None:
        self._require_process(
            self._xcode_build_args(suite["scheme"], "platform=macOS,arch=arm64", "build-for-testing"),
            log,
        )
        self._verify_packaged_candidate(log, suite["platform"])

    def _execute_suite(self, suite: dict, log: Path) -> None:
        """Run one suite and retain structured results, including partial failures."""
        name = suite["name"]
        record = self.suite_records[name]
        if suite["platform"] == "ios-simulator":
            destination = self.simulator_destination
            if not destination:
                raise GateFailure("Required iOS simulator destination is unavailable", 2, "simulator_identity")
            result_bundle = self.evidence / "results" / f"{name}.xcresult"
            if result_bundle.exists() or result_bundle.is_symlink():
                raise GateFailure(f"Refusing existing result bundle: {result_bundle}", 2, "evidence_invalid")
            result_bundle.parent.mkdir(parents=True, exist_ok=True)
            args = self._xcode_build_args(suite["scheme"], destination, "test") + [
                "-resultBundlePath",
                str(result_bundle),
                "-collect-test-diagnostics",
                "never",
            ]
            test_environment = None
            if name == "Modules":
                self._check_modules_inputs()
                test_environment = dict(os.environ, TEST_RUNNER_TZ="UTC")
            record["executionStarted"] = True
            record["commandState"] = "running"
            self._write_manifest()
            code = self._run_process(args, log, env=test_environment)
            self._record_command_result(name, record, code)
            log_text = log.read_text(encoding="utf-8", errors="replace")
            self._refine_command_failure(name, code, log_text)
            self._write_manifest()
            tests_json = self._export_xcresult(result_bundle, "tests", name, log)
            summary_json = self._export_xcresult(result_bundle, "summary", name, log)
            export_bytes = getattr(self, "_semantic_export_bytes", {})
            result = _native_result_evidence(
                tests_json, summary_json, record["targets"],
                _native_expected_context(record, self.simulator_info),
            )
            record["resultVerification"] = result
            record["semanticEvidenceSha256"] = {
                kind: hashlib.sha256(export_bytes[(name, kind)]).hexdigest()
                if (name, kind) in export_bytes else None
                for kind in ("tests", "summary")
            }
            self._write_manifest()
            _require_native_success(name, code, log_text, result)
            if name == "Modules":
                self._check_modules_inputs()
            self._verify_packaged_candidate(log, suite["platform"])
        else:
            bundle = self.derived_data / "Build" / "Products" / "Debug" / "DatabasePipelineTests.xctest"
            if not bundle.is_dir() or bundle.is_symlink():
                raise GateFailure("DatabasePipelineTests.xctest bundle is missing after build-for-testing", 2, "incomplete")
            test_log = self.evidence / "logs" / f"{name}-xctest.log"
            if test_log.exists() or test_log.is_symlink():
                raise GateFailure("Refusing existing XCTest log", 2, "evidence_invalid")
            environment = os.environ.copy()
            profile_directory = self.work / "Profiles"
            profile_directory.mkdir(parents=True, exist_ok=True)
            environment["LLVM_PROFILE_FILE"] = str(profile_directory / f"{name}-%p.profraw")
            record["executionStarted"] = True
            record["commandState"] = "running"
            record["networkIsolation"] = str(NETWORK_DENIED_XCTEST_RUNNER.relative_to(REPOSITORY_ROOT))
            self._write_manifest()
            code = self._run_process([str(NETWORK_DENIED_XCTEST_RUNNER), str(bundle)], test_log, environment)
            self._record_command_result(name, record, code)
            transcript_bytes = test_log.read_bytes()
            text = transcript_bytes.decode("utf-8", errors="replace")
            self._refine_command_failure(name, code, text)
            self._write_manifest()
            result = _database_result(text)
            record["resultVerification"] = result
            record["semanticEvidenceSha256"] = hashlib.sha256(transcript_bytes).hexdigest()
            self._write_manifest()
            _require_native_success(name, code, text, result)

    def _record_command_result(self, name: str, record: dict, code: int) -> None:
        """Persist process completion before downstream evidence handling."""
        record["commandExitCode"] = code
        record["commandState"] = "terminal"
        if code != 0:
            record["commandFailure"] = {"exitCode": code, "failureKind": "command_failure"}
            if self.first_failure is None:
                self.first_failure = {
                    "gate": f"execute_{name}",
                    "exitCode": code,
                    "failureKind": "command_failure",
                    "message": f"{name} command exited with status {code}",
                }
        self._write_manifest()

    def _refine_command_failure(self, name: str, code: int, log_text: str) -> None:
        """Classify a nonzero command while keeping it ahead of downstream errors."""
        if code == 0 or self.first_failure is None or self.first_failure.get("gate") != f"execute_{name}":
            return
        failure_kind = classify_failure(log_text)
        if failure_kind != "gate_failure":
            self.first_failure["failureKind"] = failure_kind
            self.first_failure["message"] = f"{name} command failed ({failure_kind})"

    @staticmethod
    def _packaged_extension_catalogs(bundle: Path) -> list[dict]:
        """Both extensions load PokedexCore from the containing app's Frameworks directory."""
        records = []
        for name in ("PokedexWidgetExtension", "TeamIntentHandler"):
            extension = bundle / "PlugIns" / f"{name}.appex"
            executable = extension / name
            if not executable.is_file() or list(extension.rglob("Pokedex.sqlite")) or list(extension.rglob("PokedexCore.framework")):
                raise GateFailure(f"Missing extension or duplicate catalog in {extension.name}", 2, "candidate_binding")
            def load_commands(binary: Path) -> str:
                result = subprocess.run(["/usr/bin/otool", "-l", str(binary)], capture_output=True, text=True)
                if result.returncode:
                    raise GateFailure(f"Cannot inspect packaged binary {binary.name}", 2, "candidate_binding")
                return result.stdout

            commands = load_commands(executable)
            debug_name = f"{name}.debug.dylib"
            if f"name @rpath/{debug_name} (offset " in commands:
                commands = load_commands(extension / debug_name)
            if ("name @rpath/PokedexCore.framework/PokedexCore (offset " not in commands
                    or "path @executable_path/../../Frameworks (offset " not in commands):
                raise GateFailure(f"{extension.name} lacks the containing app catalog framework linkage", 2, "candidate_binding")
            records.append({"extension": extension.name, "framework": "Frameworks/PokedexCore.framework"})
        return records

    def _export_xcresult(self, bundle: Path, kind: str, suite_name: str, log: Path) -> object | None:
        destination = self.evidence / "results" / f"{suite_name}-{kind}.json"
        try:
            destination.unlink()
        except FileNotFoundError:
            pass
        except OSError as error:
            with log.open("a", encoding="utf-8") as output:
                output.write(f"Could not remove stale xcresult export {destination}: {error}\n")
            return None
        if not bundle.is_dir():
            return None
        args = ["/usr/bin/xcrun", "xcresulttool", "get", "test-results", kind, "--path", str(bundle), "--compact"]
        try:
            result = subprocess.run(args, capture_output=True, text=True, check=False)
        except OSError as error:
            try:
                with log.open("a", encoding="utf-8") as output:
                    output.write("$ " + " ".join(args) + "\n")
                    output.write(f"xcresult export could not start: {error}\n")
            except OSError:
                pass
            return None
        with log.open("a", encoding="utf-8") as output:
            output.write("$ " + " ".join(args) + "\n")
            output.write(result.stdout)
            output.write(result.stderr)
        if result.returncode:
            return None
        try:
            document = json.loads(result.stdout)
        except json.JSONDecodeError:
            return None
        raw = result.stdout.encode("utf-8")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(raw)
        if not hasattr(self, "_semantic_export_bytes"):
            self._semantic_export_bytes = {}
        self._semantic_export_bytes[(suite_name, kind)] = raw
        return document

    def _source_database_integrity(self, log: Path) -> None:
        current = self._snapshot_source_database()
        lock_after = sha256_file(PACKAGE_LOCK)
        workspace_lock = PROJECT_PATH / "project.xcworkspace" / "xcshareddata" / "swiftpm" / "Package.resolved"
        workspace_lock_after = self._lock_snapshot(workspace_lock)
        self.provenance["sourceDatabaseAfterRun"] = current
        self.provenance["packageLock"]["sha256After"] = lock_after
        self.provenance["packageLock"]["workspaceLockAfter"] = workspace_lock_after
        atomic_json(self.evidence / "provenance.json", self.provenance)
        with log.open("a", encoding="utf-8") as output:
            output.write(json.dumps({"before": self.source_database_snapshot, "after": current}, indent=2) + "\n")
            output.write(f"Package.resolved sha256 after run: {lock_after}\n")
            output.write(f"Workspace Package.resolved after run: {workspace_lock_after}\n")
        if current != self.source_database_snapshot:
            raise GateFailure("Verification modified the checkout database or a SQLite sidecar", 2)
        if lock_after != self.initial_lock_sha:
            raise GateFailure("Verification modified Scripts/DataPipeline/Package.resolved", 2)
        if (
            self.gates.get("package_provision", {}).get("status") == "passed"
            and workspace_lock_after != {"state": "file", "sha256": self.initial_lock_sha, "bytes": PACKAGE_LOCK.stat().st_size}
        ):
            raise GateFailure("Xcode changed the workspace package lock after pinned provisioning", 2)

    def _validate_simulator_xcresult_artifacts(self, name: str) -> tuple[list[str], list[str]]:
        bundle_path = self.evidence / "results" / f"{name}.xcresult"
        missing = []
        invalid = []
        if bundle_path.is_symlink() or not bundle_path.is_dir() or not any(bundle_path.iterdir()):
            missing.append(f"results/{name}.xcresult")
        record = self.suite_records[name]
        for kind in ("tests", "summary"):
            path = self.evidence / "results" / f"{name}-{kind}.json"
            digests = record.get("semanticEvidenceSha256")
            expected = digests.get(kind) if isinstance(digests, dict) else None
            if not path.is_file() or path.is_symlink():
                missing.append(path.relative_to(self.evidence).as_posix())
            elif not isinstance(expected, str) or sha256_file(path) != expected:
                invalid.append(f"{path.relative_to(self.evidence)}: changed semantic export")
        return missing, invalid

    def _evidence_completeness(self, log: Path) -> None:
        missing = []
        invalid = []
        for required in ("manifest.json", "provenance.json"):
            if not (self.evidence / required).is_file():
                missing.append(required)
        for gate_name in self.gate_names:
            if not (self.evidence / "logs" / f"{gate_name}.log").is_file():
                missing.append(f"logs/{gate_name}.log")
            if not (self.evidence / "logs" / f"{gate_name}.exit").is_file():
                missing.append(f"logs/{gate_name}.exit")
        if not (self.evidence / "toolchain.json").is_file():
            missing.append("toolchain.json")
        if not (self.evidence / "provenance.json").is_file():
            missing.append("provenance.json")
        if self.gates.get("catalog_verify", {}).get("status") == "passed":
            relative_report = "reports/pokemon-reference/verification.json"
            reference = self.provenance.get("pokemonReference", {})
            report = self.evidence / relative_report
            if not report.is_file() or report.is_symlink():
                missing.append(relative_report)
            elif (reference.get("retainedReport") != relative_report or
                  reference.get("artifacts", {}).get("report", {}).get("sha256") != sha256_file(report)):
                invalid.append(relative_report)
            retained_pair_files = {
                "pairDescriptor": "reports/pokemon-reference/CatalogPair.json",
                "pairValidation": "reports/pokemon-reference/pair-validation.json",
            }
            if reference.get("retainedArtifacts") != {
                "report": relative_report,
                **retained_pair_files,
            }:
                invalid.append("reports/pokemon-reference/retainedArtifacts")
            for key, relative in retained_pair_files.items():
                retained_path = self.evidence / relative
                expected_hash = reference.get("artifacts", {}).get(key, {}).get("sha256")
                if not retained_path.is_file() or retained_path.is_symlink():
                    missing.append(relative)
                elif not isinstance(expected_hash, str) or sha256_file(retained_path) != expected_hash:
                    invalid.append(relative)
            reported_pipeline_files = set(self.provenance.get("pipelineReports", []))
            required_pipeline_reports = (
                "preflight.json",
                "preflight.txt",
                "validation.json",
                "validation.txt",
            )
            cache_validation_passed = (
                self.provenance.get("catalogCache", {}).get("candidateValidation", {}).get("status")
                == "passed"
            )
            if cache_validation_passed:
                required_pipeline_reports += ("cache-candidate-validation.json",)
            for name in required_pipeline_reports:
                relative = f"reports/pipeline/{name}"
                report_path = self.evidence / relative
                if relative not in reported_pipeline_files or report_path.is_symlink() or not report_path.is_file():
                    missing.append(relative)
        for suite in self.configuration["suites"]:
            name = suite["name"]
            record = self.suite_records.get(name, {})
            if self.gates.get(f"execute_{name}", {}).get("status") == "passed":
                verdict = record.get("resultVerification")
                if (not record.get("executionStarted") or record.get("commandState") != "terminal"
                        or record.get("commandExitCode") != 0):
                    invalid.append(f"{name}: missing successful native command receipt")
                if not isinstance(verdict, dict) or verdict.get("valid") is not True:
                    invalid.append(f"{name}: missing valid recorded semantic verdict")
            if record.get("executionStarted") and record.get("commandState") != "terminal":
                invalid.append(f"{name}: command interrupted before terminal receipt")
            if record.get("executionStarted"):
                if suite["platform"] == "macos":
                    xctest_log = self.evidence / "logs" / f"{name}-xctest.log"
                    if not xctest_log.is_file() or xctest_log.is_symlink():
                        missing.append(f"logs/{name}-xctest.log")
                    elif (not isinstance(record.get("semanticEvidenceSha256"), str)
                          or sha256_file(xctest_log) != record["semanticEvidenceSha256"]):
                        invalid.append(f"logs/{name}-xctest.log: changed semantic transcript")
                elif suite["platform"] == "ios-simulator":
                    suite_missing, suite_invalid = self._validate_simulator_xcresult_artifacts(name)
                    missing.extend(suite_missing)
                    invalid.extend(suite_invalid)
        for gate_name, gate_record in self.gates.items():
            if gate_name != "evidence_completeness" and gate_record.get("status") == "running":
                invalid.append(f"gates/{gate_name}: gate was still running during finalization")
        forbidden = []
        for path in self.evidence.rglob("*"):
            if path.is_file() and path.suffix.lower() in {".sqlite", ".db", ".profraw", ".o", ".swiftmodule"}:
                forbidden.append(path.relative_to(self.evidence).as_posix())
        report = {
            "checkedAt": utc_now(),
            "passed": not missing and not invalid and not forbidden,
            "missingRequiredEvidence": missing,
            "invalidRequiredEvidence": invalid,
            "forbiddenArtifactFiles": forbidden,
            "excluded": ["DerivedData", "compiled products", "source copies", "candidate SQLite database"],
        }
        atomic_json(self.evidence / "evidence-completeness.json", report)
        with log.open("a", encoding="utf-8") as output:
            output.write(json.dumps(report, indent=2) + "\n")
        if missing or invalid or forbidden:
            failure_kind = "evidence_invalid" if invalid else "incomplete" if missing else None
            raise GateFailure(
                f"Required evidence is missing, invalid, or contains excluded artifacts: {report}",
                2,
                failure_kind,
            )

    def _plan(self) -> list[tuple[str, object]]:
        plan: list[tuple[str, object]] = [
            ("preflight", self._preflight),
            ("crawler_provision", self._provision_crawler),
            ("toolchain_capture", self._capture_toolchain),
            ("package_provision", self._package_provision),
            ("network_isolation_probe", self._network_probe),
            ("catalog_verify", self._catalog_verify),
            ("candidate_database_binding", self._verify_candidate_binding),
            ("pokedex_build", self._app_build),
        ]
        return plan + self._suite_plan()

    def _suite_plan(self):
        plan = []
        for suite in self.configuration["suites"]:
            if suite["platform"] == "macos":
                plan.append((f"build_for_testing_{suite['name']}", lambda log, suite=suite: self._build_for_testing(suite, log)))
            plan.append((f"execute_{suite['name']}", lambda log, suite=suite: self._execute_suite(suite, log)))
        return plan

    def run(self) -> int:
        initialized = True
        try:
            self._initialize()
        except Exception as error:
            initialized = False
            disk_full = isinstance(error, OSError) and error.errno == errno.ENOSPC
            failure_kind = "disk_exhaustion" if disk_full else "runner_error"
            failure_code = errno.ENOSPC if disk_full else 2
            try:
                self._validate_root()
            except Exception as root_error:
                self._release_failure_reserve()
                print(
                    f"release verification refused unsafe failure recovery: {type(root_error).__name__}: {root_error}",
                    file=sys.stderr,
                )
                return failure_code
            if not self.evidence.is_dir() or self.evidence.is_symlink():
                self._release_failure_reserve()
                print(
                    f"release verification could not initialize evidence ({failure_kind}): {type(error).__name__}: {error}",
                    file=sys.stderr,
                )
                return failure_code

            if not isinstance(self.manifest, dict):
                self.manifest = {}
            if not isinstance(self.provenance, dict):
                self.provenance = {}
            if not isinstance(self.gates, dict):
                self.gates = {
                    name: {"status": "not_run", "exitCode": None, "failureKind": None}
                    for name in self.gate_names
                }
            self.suite_records = getattr(self, "suite_records", {})
            for name in self.gate_names:
                self.gates.setdefault(
                    name,
                    {"status": "not_run", "exitCode": None, "failureKind": None},
                )
            try:
                self.initial_lock_sha = sha256_file(PACKAGE_LOCK)
                workspace_lock = PROJECT_PATH / "project.xcworkspace" / "xcshareddata" / "swiftpm" / "Package.resolved"
                self.initial_workspace_lock = self._lock_snapshot(workspace_lock)
                self.source_database_snapshot = self._snapshot_source_database()
            except Exception:
                pass
            self.provenance.setdefault(
                "packageLock",
                {
                    "path": "Scripts/DataPipeline/Package.resolved",
                    "sha256Before": self.initial_lock_sha,
                    "workspaceLockBefore": self.initial_workspace_lock,
                },
            )
            self.provenance.setdefault("sourceDatabaseBefore", self.source_database_snapshot)
            self.manifest.setdefault("task", "PikaDex release verification")
            self.manifest.setdefault("startedAt", utc_now())
            self.manifest["initializationState"] = "failed"

            gate_name = "preflight" if "preflight" in self.gates else next(iter(self.gates), "runner")

            def record_initialization_failure(_log: Path) -> None:
                raise GateFailure(
                    f"Verification runner initialization failed: {type(error).__name__}: {error}",
                    failure_code,
                    failure_kind,
                )

            if gate_name in self.gates:
                self._gate(gate_name, record_initialization_failure)
            elif self.first_failure is None:
                self.first_failure = {
                    "gate": "runner_initialization",
                    "exitCode": failure_code,
                    "failureKind": failure_kind,
                    "message": f"{type(error).__name__}: {error}",
                }
            try:
                atomic_json(self.evidence / "provenance.json", self.provenance)
                self._write_manifest()
            except OSError:
                pass

        if initialized:
            try:
                for name, action in self._plan():
                    if not self._gate(name, action):
                        break
            except Exception as error:
                if self.first_failure is None:
                    self.first_failure = {
                        "gate": "runner",
                        "exitCode": 2,
                        "failureKind": "runner_error",
                        "message": f"{type(error).__name__}: {error}",
                    }
        # Integrity and evidence finalization run even after a gate failure.
        for name, action in (
            ("source_database_integrity", self._source_database_integrity),
            ("evidence_completeness", self._evidence_completeness),
        ):
            self._gate(name, action)
        self._release_failure_reserve()
        self.manifest["finishedAt"] = utc_now()
        self.manifest["runState"] = "failed" if self.first_failure else "passed"
        self.manifest["firstFailure"] = self.first_failure
        self._write_manifest()
        print(f"Verification {'failed' if self.first_failure else 'passed'}; evidence: {self.evidence}", flush=True)
        if self.first_failure:
            return int(self.first_failure["exitCode"])
        return 0


def main() -> int:
    runner = None
    try:
        runner = VerificationRunner()
        return runner.run()
    except Exception as error:
        disk_full = isinstance(error, OSError) and error.errno == errno.ENOSPC
        if disk_full and runner is not None:
            try:
                runner._release_failure_reserve()
            except OSError:
                pass
        failure_kind = "disk_exhaustion" if disk_full else "runner_error"
        print(
            f"release verification could not start ({failure_kind}): {type(error).__name__}: {error}",
            file=sys.stderr,
        )
        if disk_full:
            return errno.ENOSPC
        return 2


if __name__ == "__main__":
    sys.exit(main())
