#!/usr/bin/env python3
"""Run the shared, evidence-producing PikaDex CI and local verification gate."""

from __future__ import annotations

import collections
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
import time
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
    "Scripts.tests.test_capture_simulator_failure",
    "Scripts.tests.test_catalog_cache",
    "Scripts.tests.test_ci_catalog_verification",
    "Scripts.tests.test_pokemon_reference_verification",
    "Scripts.tests.test_capture_destinations",
    "Scripts.tests.test_generated_database_selection",
    "Scripts.tests.test_disposable_simulator",
)


class VerificationError(RuntimeError):
    pass


class GateFailure(RuntimeError):
    def __init__(self, message: str, exit_code: int = 1, failure_kind: str | None = None):
        super().__init__(message)
        self.exit_code = max(1, min(int(exit_code), 255))
        self.failure_kind = failure_kind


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


def normalize_test_identifier(identifier: str) -> str:
    """Normalize Xcode and XCTest names to a stable class/method identity."""
    value = identifier.strip().strip("\"'")
    objc = re.search(r"-\[([^\s\]]+)\s+([^\]]+)\]", value)
    if objc:
        class_name = objc.group(1).split(".")[-1]
        return f"{class_name}/{objc.group(2).split()[0]}"
    value = re.sub(r"\(\)$", "", value)
    parts = [part for part in re.split(r"[/.:]", value) if part and not part.endswith(".xctest")]
    if len(parts) < 2:
        raise VerificationError(f"Cannot normalize test identity: {identifier!r}")
    method = parts[-1]
    if method.startswith("-"):
        method = method[1:]
    return f"{parts[-2].split('.')[-1]}/{method}"


def _swift_testing_cases(code: str) -> dict[str, list[str]]:
    """Accept named struct suites and finite integer arguments seen in Xcode 27.2."""
    cases = {}
    stack = []
    tokens = re.compile(
        r"@Suite\s+struct\s+(?P<suite>\w+)\s*\{"
        r"|@Test(?:\(arguments:\s*\[(?P<args>\d+(?:,\s*\d+)*)\]\))?\s+"
        r"func\s+(?P<method>\w+)\((?P<parameter>_ \w+: Int)?\)"
        r"|@(?:Suite|Test)\b|[{}]"
    )
    for token in tokens.finditer(code):
        if token['suite']:
            stack.append(token['suite'])
        elif token['method']:
            if not stack or None in stack or bool(token['args']) != bool(token['parameter']):
                raise VerificationError("Unsupported Swift Testing declaration")
            arguments = [item.strip() for item in token['args'].split(",")] if token['args'] else []
            key = "/".join(stack + [token['method'] + ("(_:)" if arguments else "")])
            if key in cases or len(set(arguments)) != len(arguments):
                raise VerificationError(f"Duplicate Swift Testing case or argument in {key}")
            cases[key] = arguments
        elif token[0] == "{":
            stack.append(None)
        elif token[0] == "}":
            if stack:
                stack.pop()
        else:
            raise VerificationError(f"Unsupported Swift Testing syntax at {token.start()}")
    return cases


def _is_failure_message(node: object) -> bool:
    """Recognize the diagnostic leaf Xcode attaches to a failed XCTest case."""
    if not isinstance(node, dict) or set(node) != {"nodeType", "name", "sourceLocation"}:
        return False
    location = node["sourceLocation"]
    return (
        node["nodeType"] == "Failure Message"
        and isinstance(node["name"], str) and bool(node["name"].strip())
        and isinstance(location, dict) and set(location) == {"filePath", "lineNumber"}
        and isinstance(location["filePath"], str) and bool(location["filePath"].strip())
        and type(location["lineNumber"]) is int and location["lineNumber"] > 0
    )


def _check_compiled_hierarchy(document: dict, targets: list[dict], *, results: bool) -> list[dict]:
    """Match the Xcode tree to its target and validate arguments below each counted test."""
    owned = {target["targetName"]: target for target in targets}
    cases = []
    bundles = []
    def result_url(target, *parts):
        project = target.get("projectName", PROJECT_PATH.stem)
        return "/".join(("test://com.apple.xcode", project, target["targetName"], *parts))

    def walk(node, target=None, suites=()):
        if not isinstance(node, dict):
            raise VerificationError("Invalid Xcode hierarchy")
        kind = node.get("nodeType" if results else "kind")
        name = node.get("name")
        if not isinstance(name, str) or not name:
            raise VerificationError("Unnamed Xcode node")
        if kind in ("target", "Unit test bundle", "UI test bundle"):
            if target or name not in owned:
                raise VerificationError(f"Unexpected test target {name}")
            target = owned[name]
            bundles.append(name)
        elif kind in ("class", "suite", "Test Suite"):
            suites += (name,)
        elif kind in ("test", "Test Case"):
            if not target or not suites:
                raise VerificationError("Missing Xcode target or suite")
            if name.endswith(")()"):
                raise VerificationError(f"Repeated test signature in {name}")
            key = "/".join((*suites, name.removesuffix("()")))
            identifiers = (key,) if key.endswith(")") else (key, key + "()")
            if key not in target["sourceTests"] + target["conditionalSourceTestCandidates"]:
                raise VerificationError(f"Unexpected test in {target['targetName']}: {key}")
            for field in ("nodeIdentifier", "testIdentifier", "identifier"):
                if field in node and node[field] not in identifiers:
                    raise VerificationError(f"Inconsistent explicit identity for {key}")
            record = {"identifier": key, "target": target["targetName"]}
            if results:
                record["result"] = node.get("result")
                url = node.get("nodeIdentifierURL")
                if url not in tuple(result_url(target, value) for value in identifiers):
                    raise VerificationError(f"Inconsistent result URL for {key}")
                arguments = target.get("testArguments", {}).get(key, [])
                children = node.get("children", [])
                if not isinstance(children, list):
                    raise VerificationError("Invalid argument list")
                # Swift Testing includes even zero-argument tests in testArguments.
                if (kind == "Test Case" and record["result"] == "Failed"
                        and key not in target.get("testArguments", {})
                        and len(children) == 1 and _is_failure_message(children[0])):
                    children = []
                observed = []
                for child in children:
                    if not isinstance(child, dict) or child.get("nodeType") != "Arguments":
                        raise VerificationError(f"Unexpected result child of {key}")
                    value = child.get("name")
                    if not isinstance(value, str) or child.get("result") != "Passed" or child.get("children"):
                        raise VerificationError(f"Invalid argument result for {key}")
                    if child.get("nodeIdentifierURL") != url + "?args=" + hashlib.sha256(value.encode()).hexdigest():
                        raise VerificationError(f"Wrong argument identity for {key}")
                    observed.append(value)
                if sorted(observed) != sorted(arguments):
                    raise VerificationError(f"Argument inventory mismatch for {key}")
                if arguments:
                    record["arguments"] = children
            elif node.get("children"):
                raise VerificationError("Unexpected children of enumerated declaration")
            cases.append(record)
            return
        elif kind not in ("plan", "Test Plan") or target:
            raise VerificationError(f"Unsupported Xcode container {kind}")
        if results and "nodeIdentifierURL" in node and (
                not target or node["nodeIdentifierURL"] != result_url(target, *suites)):
            raise VerificationError(f"Inconsistent container URL for {name}")
        children = node.get("children")
        if not isinstance(children, list) or not children:
            raise VerificationError("Missing Xcode children")
        for child in children:
            walk(child, target, suites)
    roots = document.get("testNodes" if results else "values")
    if document.get("errors") or not isinstance(roots, list) or len(roots) != 1:
        raise VerificationError("Invalid Xcode test plan")
    walk(roots[0])
    if sorted(bundles) != sorted(owned) or not cases:
        raise VerificationError("Wrong Xcode bundle inventory")
    return cases


def extract_enumerated_tests(document: object, targets: list[dict] | None = None) -> list[str]:
    """Read Xcode's compiled cases and reject malformed explicit identities.

    A suite/name hierarchy supplies an identity only when Xcode omits all
    identity fields. A present field must contain a nonempty string.
    """
    if targets and any("testArguments" in target for target in targets):
        return [case["identifier"] for case in _check_compiled_hierarchy(document, targets, results=False)]
    if isinstance(document, dict) and document.get("errors"):
        raise VerificationError(f"Xcode compiled test enumeration reported errors: {document['errors']}")
    found: list[str] = []

    def walk(node: object, ancestors: tuple[str, ...] = ()) -> None:
        if isinstance(node, list):
            for child in node:
                walk(child, ancestors)
            return
        if not isinstance(node, dict):
            return
        node_type = node.get("nodeType")
        node_kind = node.get("kind")
        name = node.get("name")
        path = ancestors + ((name,) if isinstance(name, str) and name else ())
        if node_type in {"Test Case", "Test Method", "Test"} or node_kind == "test":
            identity_field = next(
                (
                    field
                    for field in ("nodeIdentifier", "testIdentifier", "identifier")
                    if field in node
                ),
                None,
            )
            if identity_field is None:
                if len(path) < 2:
                    raise VerificationError("Xcode enumeration contains a test case without an identity")
                identity = "/".join(path[-2:])
            else:
                identity = node[identity_field]
                if not isinstance(identity, str) or not identity.strip():
                    raise VerificationError("Xcode enumeration contains a test case with an invalid explicit identity")
            found.append(normalize_test_identifier(identity))
            return
        for value in node.values():
            if isinstance(value, (dict, list)):
                walk(value, path)

    walk(document)
    if not found:
        raise VerificationError("Xcode compiled test enumeration contains no executable test cases")
    return found


def _mask_non_code(source: str) -> str:
    """Blank Swift comments and string literals while preserving offsets and lines."""
    chars = list(source)
    size = len(source)

    def blank(start: int, end: int) -> None:
        for position in range(start, end):
            if chars[position] not in "\r\n":
                chars[position] = " "

    index = 0
    while index < size:
        if source.startswith("//", index):
            end = source.find("\n", index)
            if end < 0:
                end = size
            blank(index, end)
            index = end
            continue
        if source.startswith("/*", index):
            start = index
            depth = 1
            index += 2
            while index < size and depth:
                if source.startswith("/*", index):
                    depth += 1
                    index += 2
                elif source.startswith("*/", index):
                    depth -= 1
                    index += 2
                else:
                    index += 1
            blank(start, index)
            continue

        string_start = index
        hash_count = 0
        while index + hash_count < size and source[index + hash_count] == "#":
            hash_count += 1
        quote_index = index + hash_count
        if quote_index < size and source[quote_index] == '"':
            quote_count = 3 if source.startswith('"""', quote_index) else 1
            delimiter = '"' * quote_count + "#" * hash_count
            index = quote_index + quote_count
            while index < size:
                if source.startswith(delimiter, index):
                    index += len(delimiter)
                    break
                if source[index] == "\\":
                    escape_length = 1 + hash_count
                    if index + escape_length < size:
                        index += escape_length + 1
                        continue
                index += 1
            blank(string_start, index)
            continue
        index += 1
    return "".join(chars)


def _source_test_declarations_from_code(code: str) -> list[str]:
    class_pattern = re.compile(r"\bclass\s+([A-Za-z_][A-Za-z0-9_]*)\s*:\s*([^\{]+)\{")
    method_pattern = re.compile(r"\bfunc\s+(test[A-Za-z0-9_]+)\s*(?:<[^>]*>\s*)?\(")
    declarations: list[str] = []
    test_classes: set[str] = set()

    def matching_brace(opening: int) -> int:
        depth = 1
        position = opening + 1
        while position < len(code) and depth:
            if code[position] == "{":
                depth += 1
            elif code[position] == "}":
                depth -= 1
            position += 1
        return position - 1

    for match in class_pattern.finditer(code):
        class_name, bases = match.group(1), match.group(2)
        if not re.search(r"\bXCTestCase\b", bases):
            continue
        test_classes.add(class_name)
        opening = code.find("{", match.start(), match.end())
        closing = matching_brace(opening)
        if closing < opening:
            raise VerificationError(f"Unclosed XCTest class body for {class_name}")
        body = code[opening + 1:closing]
        for method in method_pattern.finditer(body):
            method_position = opening + 1 + method.start()
            depth = 0
            for character in code[opening + 1:method_position]:
                if character == "{":
                    depth += 1
                elif character == "}":
                    depth -= 1
            if depth == 0:
                declarations.append(f"{class_name}/{method.group(1)}")

    extension_pattern = re.compile(r"\bextension\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{")
    for match in extension_pattern.finditer(code):
        class_name = match.group(1)
        if class_name not in test_classes:
            continue
        opening = code.find("{", match.start(), match.end())
        closing = matching_brace(opening)
        body = code[opening + 1:closing]
        for method in method_pattern.finditer(body):
            method_position = opening + 1 + method.start()
            depth = 0
            for character in code[opening + 1:method_position]:
                if character == "{":
                    depth += 1
                elif character == "}":
                    depth -= 1
            if depth == 0:
                declarations.append(f"{class_name}/{method.group(1)}")
    declarations.extend(_swift_testing_cases(code))
    return sorted(declarations)


def _without_conditional_compilation(code: str) -> str:
    """Remove conditional regions so inactive test methods stay optional."""
    chars = list(code)
    directives = re.compile(r"(?m)^[ \t]*#(if|elseif|else|endif)\b[^\r\n]*")
    depth = 0
    start = None
    for match in directives.finditer(code):
        directive = match.group(1)
        if directive == "if":
            if depth == 0:
                start = match.start()
            depth += 1
        elif directive == "endif":
            if depth == 0:
                raise VerificationError("Swift conditional compilation has an unmatched #endif")
            depth -= 1
            if depth == 0 and start is not None:
                for position in range(start, match.end()):
                    if chars[position] not in "\r\n":
                        chars[position] = " "
                start = None
    if depth:
        raise VerificationError("Swift conditional compilation has an unmatched #if")
    return "".join(chars)


def source_test_expectations(source: str) -> tuple[list[str], list[str]]:
    """Separate unconditional tests from conditional source candidates."""
    code = _mask_non_code(source)
    all_declarations = set(_source_test_declarations_from_code(code))
    unconditional = _source_test_declarations_from_code(_without_conditional_compilation(code))
    if len(set(unconditional)) != len(unconditional):
        raise VerificationError("Duplicate unconditional test declaration")
    required = set(unconditional)
    return sorted(required), sorted(all_declarations - required)


def source_test_declarations(source: str) -> list[str]:
    """Find source candidates; Xcode enumeration remains the executable inventory."""
    required, conditional = source_test_expectations(source)
    return sorted(set(required) | set(conditional))


def reconcile_source_and_enumeration(
    source_tests: list[str],
    enumerated_tests: list[str],
    conditional_source_tests: list[str] | None = None,
) -> dict:
    source_set = set(source_tests)
    conditional_set = set(conditional_source_tests or []) - source_set
    executable_set = set(enumerated_tests)
    duplicates = sorted(
        identifier
        for identifier, count in collections.Counter(enumerated_tests).items()
        if count > 1
    )
    missing = sorted(source_set - executable_set)
    extra = sorted(executable_set - source_set - conditional_set)
    return {
        "sourceDeclarations": sorted(source_set),
        "conditionalSourceCandidates": sorted(conditional_set),
        "compiledEnumeration": sorted(executable_set),
        "sourceDeclarationCount": len(source_set) + len(conditional_set),
        "unconditionalSourceDeclarationCount": len(source_set),
        "conditionalSourceCandidateCount": len(conditional_set),
        "compiledEnumerationCount": len(enumerated_tests),
        "missingFromCompiledEnumeration": missing,
        "extraInCompiledEnumeration": extra,
        "duplicateCompiledIdentities": duplicates,
        "passed": bool(source_set or conditional_set) and not missing and not extra and not duplicates,
    }


def reconcile_target_enumeration(targets: list[dict], executable: list[str]) -> bool:
    """Require compiled cases for every target using its unique source identities."""
    passed = True
    for target in targets:
        owned = set(target["sourceTests"]) | set(target["conditionalSourceTestCandidates"])
        compiled = [identity for identity in executable if identity in owned]
        report = reconcile_source_and_enumeration(
            target["sourceTests"], compiled, target["conditionalSourceTestCandidates"]
        )
        report["emptyCompiledInventory"] = not compiled
        report["passed"] = report["passed"] and bool(compiled)
        target.update({
            "compiledExecutableTests": sorted(compiled),
            "compiledExecutableCount": len(compiled),
            "sourceReconciliation": report,
        })
        passed = passed and report["passed"]
    return passed


def reconcile_results(
    expected: list[str], actual: list[dict], reported_total: int | None
) -> dict:
    """Compare case results with the compiled inventory and summary count.

    Every result needs a nonempty identifier, even when the reported total
    matches the number of observed records.
    """
    expected_counts = collections.Counter(expected)
    actual_identifiers = [
        entry["identifier"]
        for entry in actual
        if isinstance(entry.get("identifier"), str) and entry["identifier"].strip()
    ]
    actual_counts = collections.Counter(actual_identifiers)
    issues: list[str] = []
    if not expected:
        issues.append("empty")
    if any(count > 1 for count in expected_counts.values()):
        issues.append("duplicate_expected")
    if any(count > 1 for count in actual_counts.values()):
        issues.append("duplicate")
    if expected_counts - actual_counts:
        issues.append("missing")
    if actual_counts - expected_counts:
        issues.append("extra")
    statuses = [str(entry.get("result", "unknown")).lower() for entry in actual]
    if any(status in {"skipped", "skip"} for status in statuses):
        issues.append("skipped")
    if any(status in {"failed", "failure"} for status in statuses):
        issues.append("failed")
    if any(status not in {"passed", "pass", "failed", "failure", "skipped", "skip"} for status in statuses):
        issues.append("unknown_result")
    if len(actual_identifiers) != len(actual):
        issues.append("incomplete")
    if reported_total is None or reported_total != len(actual):
        issues.append("incomplete")
    if not actual:
        issues.append("empty")
    counts = {name: statuses.count(name) for name in ("passed", "failed", "skipped")}
    counts["other"] = len(statuses) - sum(counts.values())
    return {
        "passed": not issues,
        "issues": sorted(set(issues)),
        "expectedCount": len(expected),
        "reportedTotal": reported_total,
        "observedCount": len(actual),
        "counts": counts,
        "missing": sorted(expected_counts - actual_counts),
        "extra": sorted(actual_counts - expected_counts),
        "duplicates": sorted(
            identifier for identifier, count in actual_counts.items() if count > 1
        ),
        "cases": actual,
    }


def record_target_results(targets: list[dict], cases: list[dict], suite_report: dict) -> None:
    """Retain each target's observed results alongside the suite summary check."""
    reports = []
    for target in targets:
        owned = set(target["sourceTests"]) | set(target["conditionalSourceTestCandidates"])
        observed = [case for case in cases if case.get("identifier") in owned]
        report = reconcile_results(target.get("compiledExecutableTests", []), observed, len(observed))
        target["resultVerification"] = report
        reports.append({
            "targetName": target["targetName"],
            "targetIdentifier": target["targetIdentifier"],
            "verification": report,
        })
        if not report["passed"]:
            suite_report["passed"] = False
            suite_report["issues"] = sorted(set(suite_report["issues"] + report["issues"]))
    suite_report["targets"] = reports


def _result_nodes(document: object) -> list[dict]:
    if not isinstance(document, dict) or not isinstance(document.get("testNodes"), list):
        raise VerificationError("xcresult test results must contain a top-level testNodes array")
    if not document["testNodes"]:
        raise VerificationError("xcresult testNodes array is empty")
    cases: list[dict] = []

    def walk(node: object, ancestors: tuple[str, ...] = ()) -> None:
        if isinstance(node, list):
            if not node:
                raise VerificationError("xcresult test tree contains an empty wrapper array")
            for child in node:
                walk(child, ancestors)
            return
        if not isinstance(node, dict):
            raise VerificationError("xcresult test tree contains a non-object node")
        node_type = node.get("nodeType")
        name = node.get("name")
        path = ancestors + ((name,) if isinstance(name, str) and name else ())
        if node_type is None:
            children = node.get("children")
            if not isinstance(children, list) or not children:
                raise VerificationError("xcresult grouping node without nodeType must contain children")
            for child in children:
                walk(child, path)
            return
        if not isinstance(node_type, str) or not node_type:
            raise VerificationError("xcresult test tree node has an invalid nodeType")
        if node_type in {"Test Case", "Test Method", "Test"}:
            identity_key = next(
                (key for key in ("nodeIdentifier", "testIdentifier", "identifier") if key in node),
                None,
            )
            if identity_key is not None:
                identity = node[identity_key]
                if not isinstance(identity, str) or not identity.strip():
                    raise VerificationError("Test result contains a malformed stable identity")
            else:
                if len(path) < 2:
                    raise VerificationError("Test result contains a case without a stable identity")
                identity = "/".join(path[-2:])
            result = node.get("result")
            if result is None:
                result = "Not Run"
            elif not isinstance(result, str) or not result:
                raise VerificationError("xcresult test case has no result")
            cases.append({"identifier": normalize_test_identifier(identity), "result": result})
            return
        children = node.get("children", [])
        if not isinstance(children, list):
            raise VerificationError("xcresult test tree node children must be an array")
        if not children:
            raise VerificationError(f"xcresult grouping node has no child results: {node_type}")
        for child in children:
            walk(child, path)

    for node in document["testNodes"]:
        walk(node)
    if not cases:
        raise VerificationError("xcresult test tree contains no executed test cases")
    return cases


def _summary_count(document: object) -> int | None:
    if not isinstance(document, dict):
        return None
    count = document.get("totalTestCount")
    if not isinstance(count, int) or isinstance(count, bool) or count < 0:
        return None
    return count


def _modules_native_expected_context(suite_record: dict, simulator_info: dict) -> dict:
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
            "osBuildNumber": "24A434",
        },
    }


def _modules_native_result_evidence(
    tests_document: object | None,
    summary_document: object | None,
    targets: list[dict],
    expected_context: dict,
) -> dict:
    """Check native status, selected context, and nonempty results for each Modules bundle."""
    issues: list[str] = []
    explicit_skip = False
    explicit_failure = False
    expected = [target.get("targetName") for target in targets if isinstance(target, dict)]
    if (
        not expected
        or len(expected) != len(targets)
        or any(not isinstance(name, str) or not name for name in expected)
        or len(set(expected)) != len(expected)
    ):
        issues.append("required Modules target names are invalid")

    summary_result = None
    counts: dict[str, int | None] = {
        "totalTestCount": None,
        "passedTests": None,
        "failedTests": None,
        "skippedTests": None,
    }
    if not isinstance(summary_document, dict):
        issues.append("xcresult summary export is unavailable or malformed")
    else:
        summary_result = summary_document.get("result")
        if isinstance(summary_result, str) and summary_result.casefold() in {"skip", "skipped"}:
            explicit_skip = True
        if isinstance(summary_result, str) and summary_result.casefold() in {"fail", "failed"}:
            explicit_failure = True
        if summary_result != "Passed":
            issues.append("xcresult summary did not report Passed")
        for key in counts:
            value = summary_document.get(key)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                issues.append(f"xcresult summary has no valid {key}")
            else:
                counts[key] = value
        if counts["totalTestCount"] == 0:
            issues.append("xcresult summary reported no executed tests")
        if counts["failedTests"] is not None and counts["failedTests"] > 0:
            issues.append("xcresult summary reported failed tests")
            explicit_failure = True
        if counts["skippedTests"] is not None and counts["skippedTests"] > 0:
            issues.append("xcresult summary reported skipped tests")
            explicit_skip = True
        if (
            counts["totalTestCount"] is not None
            and counts["passedTests"] is not None
            and counts["passedTests"] != counts["totalTestCount"]
        ):
            issues.append("xcresult summary pass count differs from total tests")

    bundle_results: dict[str, dict] = {}
    cases_by_bundle: set[str] = set()
    roots = tests_document.get("testNodes") if isinstance(tests_document, dict) else None
    if (
        not isinstance(tests_document, dict)
        or not isinstance(roots, list)
        or not roots
        or tests_document.get("errors") not in (None, [])
    ):
        issues.append("xcresult test tree is unavailable or malformed")
        roots = []

    execution_metadata = {
        "testPlan": None,
        "configurationName": None,
        "configurationId": None,
        "device": None,
    }
    if (
        not isinstance(expected_context, dict)
        or not isinstance(expected_context.get("testPlan"), str)
        or not expected_context.get("testPlan")
        or not isinstance(expected_context.get("configurationName"), str)
        or not expected_context.get("configurationName")
        or not isinstance(expected_context.get("device"), dict)
        or any(
            not isinstance(value, str) or not value
            for value in expected_context.get("device", {}).values()
        )
    ):
        issues.append("expected Modules native execution context is unavailable")
        expected_context = {}

    if expected_context:
        plan_roots = [
            root for root in roots
            if isinstance(root, dict) and root.get("nodeType") == "Test Plan"
        ]
        if len(plan_roots) != 1:
            issues.append("xcresult test tree does not contain one native test plan")
        else:
            execution_metadata["testPlan"] = plan_roots[0].get("name")
            if plan_roots[0].get("name") != expected_context["testPlan"]:
                issues.append("xcresult test plan differs from the selected Modules plan")

        plan_configurations = (
            tests_document.get("testPlanConfigurations")
            if isinstance(tests_document, dict) else None
        )
        if not isinstance(plan_configurations, list) or len(plan_configurations) != 1 or not isinstance(plan_configurations[0], dict):
            issues.append("xcresult test plan configuration is unavailable or ambiguous")
            test_configuration = None
        else:
            test_configuration = plan_configurations[0]
            execution_metadata["configurationName"] = test_configuration.get("configurationName")
            execution_metadata["configurationId"] = test_configuration.get("configurationId")
            if test_configuration.get("configurationName") != expected_context["configurationName"]:
                issues.append("xcresult test plan configuration differs from the selected configuration")
            if not isinstance(test_configuration.get("configurationId"), str) or not test_configuration["configurationId"]:
                issues.append("xcresult test plan configuration identifier is invalid")

        devices = tests_document.get("devices") if isinstance(tests_document, dict) else None
        if not isinstance(devices, list) or len(devices) != 1 or not isinstance(devices[0], dict):
            issues.append("xcresult test destination is unavailable or ambiguous")
        else:
            device_fields = expected_context["device"]
            execution_metadata["device"] = {
                key: devices[0].get(key) for key in device_fields
            }
            if execution_metadata["device"] != device_fields:
                issues.append("xcresult test destination differs from the resolved simulator")

        device_configurations = (
            summary_document.get("devicesAndConfigurations")
            if isinstance(summary_document, dict) else None
        )
        if not isinstance(device_configurations, list) or len(device_configurations) != 1 or not isinstance(device_configurations[0], dict):
            issues.append("xcresult summary destination is unavailable or ambiguous")
        else:
            device_configuration = device_configurations[0]
            summary_device = device_configuration.get("device")
            if not isinstance(summary_device, dict):
                issues.append("xcresult summary destination is malformed")
            elif {
                key: summary_device.get(key) for key in expected_context["device"]
            } != expected_context["device"]:
                issues.append("xcresult summary destination differs from the resolved simulator")

            summary_configuration = device_configuration.get("testPlanConfiguration")
            if (
                not isinstance(summary_configuration, dict)
                or summary_configuration.get("configurationName") != expected_context["configurationName"]
            ):
                issues.append("xcresult summary configuration differs from the selected configuration")
            elif not isinstance(summary_configuration.get("configurationId"), str) or not summary_configuration["configurationId"]:
                issues.append("xcresult summary configuration identifier is invalid")
            elif isinstance(test_configuration, dict) and (
                summary_configuration["configurationId"] != test_configuration.get("configurationId")
            ):
                issues.append("xcresult plan configuration identifiers disagree")

            for key, flag, label in (
                ("failedTests", "explicitFailure", "failed"),
                ("skippedTests", "explicitSkip", "skipped"),
            ):
                if key not in device_configuration:
                    continue
                value = device_configuration[key]
                if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                    issues.append(f"xcresult summary destination has an invalid {key} count")
                elif value > 0:
                    issues.append(f"xcresult summary destination reported {value} {label} tests")
                    if flag == "explicitFailure":
                        explicit_failure = True
                    else:
                        explicit_skip = True

    bundle_kinds = {"target", "Unit test bundle", "UI test bundle"}
    case_kinds = {"Test Case", "Test Method", "Test"}

    def visit(node: object, current_bundle: str | None = None) -> None:
        nonlocal explicit_skip, explicit_failure
        if not isinstance(node, dict):
            issues.append("xcresult test tree contains a non-object node")
            return
        kind = node.get("nodeType")
        if not isinstance(kind, str) or not kind:
            issues.append("xcresult test tree contains a node without nodeType")
            return
        name = node.get("name")
        if kind in bundle_kinds:
            normalized_name = name.removesuffix(".xctest") if isinstance(name, str) else ""
            if current_bundle is not None:
                issues.append("xcresult test tree contains nested test bundles")
            elif normalized_name not in expected:
                issues.append(f"xcresult test tree contains unexpected bundle {normalized_name!r}")
            elif normalized_name in bundle_results:
                issues.append(f"xcresult test tree contains duplicate bundle {normalized_name}")
            else:
                current_bundle = normalized_name
                bundle_results[normalized_name] = {"result": node.get("result")}
                if node.get("result") != "Passed":
                    issues.append(f"{normalized_name} bundle did not report Passed")
        result = node.get("result")
        if isinstance(result, str) and result.casefold() in {"skip", "skipped"}:
            explicit_skip = True
        if isinstance(result, str) and result.casefold() in {"fail", "failed"}:
            explicit_failure = True
        if result is not None and result != "Passed":
            issues.append(f"xcresult node reported non-passing result {result!r}")
        if kind in case_kinds:
            if current_bundle is None:
                issues.append("xcresult test case is outside a required bundle")
            else:
                cases_by_bundle.add(current_bundle)
            if result != "Passed":
                issues.append("xcresult test case did not report Passed")
        children = node.get("children", [])
        if not isinstance(children, list):
            issues.append("xcresult test tree children are malformed")
            return
        for child in children:
            visit(child, current_bundle)

    for root in roots:
        visit(root)
    if set(bundle_results) != set(expected):
        issues.append("xcresult test tree does not contain every required Modules bundle")
    if cases_by_bundle != set(expected):
        issues.append("one or more Modules bundles have no executed test case")
    bundles = [
        {
            "targetName": name,
            "result": bundle_results.get(name, {}).get("result"),
            "hasExecutedTest": name in cases_by_bundle,
        }
        for name in sorted(set(expected))
    ]
    return {
        "valid": not issues,
        "issues": sorted(set(issues)),
        "summaryResult": summary_result,
        "summaryCounts": counts,
        "bundles": bundles,
        "executionMetadata": execution_metadata,
        "explicitSkip": explicit_skip,
        "explicitFailure": explicit_failure,
    }


def _validate_xcresult_evidence(
    tests_document: object | None,
    summary_document: object | None,
    expected: list[str],
    targets: list[dict] | None = None,
) -> dict:
    issues = []
    parse_issues = []
    cases = None
    if tests_document is None:
        issues.append("The xcresult test tree export is unavailable.")
    else:
        try:
            if targets and any("testArguments" in target for target in targets):
                cases = _check_compiled_hierarchy(tests_document, targets, results=True)
            else:
                cases = _result_nodes(tests_document)
        except VerificationError as error:
            parse_issues.append(f"xcresult tests: {error}")
            issues.append("The xcresult test tree is not structurally valid.")

    summary_count = None
    if summary_document is None:
        issues.append("The xcresult summary export is unavailable.")
    else:
        summary_count = _summary_count(summary_document)
        if summary_count is None:
            issues.append("The xcresult summary has no valid executed-test count.")
        elif cases is not None and summary_count != len(cases):
            issues.append(
                f"The xcresult summary count {summary_count} does not match the test tree count {len(cases)}."
            )

    valid = (
        not issues
        and not parse_issues
        and bool(cases)
        and summary_count is not None
        and summary_count == len(cases)
    )
    verification = reconcile_results(expected, cases or [], summary_count)
    if not valid:
        verification["issues"] = sorted(set(verification["issues"] + ["evidence_invalid"]))
        verification["passed"] = False
    return {
        "cases": cases,
        "summaryCount": summary_count,
        "issues": issues,
        "parseIssues": parse_issues,
        "testsExported": tests_document is not None,
        "summaryExported": summary_document is not None,
        "valid": valid,
        "verification": verification,
    }


def _xcresult_record_state(
    validation: dict,
    bundle_available: bool,
    stored_record: object = None,
    require_success: bool = False,
) -> tuple[dict, list[str]]:
    issues = list(validation["issues"])
    if not bundle_available:
        issues.append("The expected xcresult bundle is missing.")
    fields = {
        "xcresultBundleAvailable": bundle_available,
        "xcresultTestsExported": validation["testsExported"],
        "xcresultSummaryExported": validation["summaryExported"],
        "xcresultEvidenceValid": bundle_available and validation["valid"],
        "xcresultEvidenceIssues": issues,
        "xcresultSummaryCount": validation["summaryCount"],
        "xcresultObservedCount": (
            len(validation["cases"]) if validation["cases"] else None
        ),
    }
    record_issues = []
    if require_success:
        if not isinstance(stored_record, dict):
            record_issues.append("Structured xcresult result record is not an object.")
        else:
            if bundle_available and any(
                stored_record.get(key) != value for key, value in fields.items()
            ):
                record_issues.append("Structured xcresult metadata does not match its artifacts.")
            if not validation["valid"] or not validation["verification"]["passed"]:
                record_issues.append("Structured xcresult evidence does not pass validation.")
            if stored_record.get("resultSource") != "xcresult" or stored_record.get("xcodebuildExitCode") != 0:
                record_issues.append("Structured xcresult result source or xcodebuild exit status is invalid.")
            stored_verification = stored_record.get("verification")
            verification = validation["verification"]
            verification_keys = (
                "passed",
                "issues",
                "expectedCount",
                "reportedTotal",
                "observedCount",
                "counts",
                "missing",
                "extra",
                "duplicates",
                "cases",
            )
            if not isinstance(stored_verification, dict) or any(
                stored_verification.get(key) != verification.get(key) for key in verification_keys
            ):
                record_issues.append("Structured test identities are not reconciled with xcresult exports.")
    return fields, record_issues


def parse_xctest_log(log_text: str) -> tuple[list[dict], int | None, list[str]]:
    cases: list[dict] = []
    case_pattern = re.compile(
        r"Test Case ['\"](?P<identifier>.*?)['\"]\s+(?P<result>passed|failed|skipped|expected failure)\b",
        re.IGNORECASE,
    )
    for match in case_pattern.finditer(log_text):
        result = match.group("result").lower()
        cases.append(
            {
                "identifier": normalize_test_identifier(match.group("identifier")),
                "result": "Passed" if result == "passed" else "Skipped" if result == "skipped" else "Failed",
            }
        )
    summary_pattern = re.compile(
        r"(?:^|\n)[ \t]*Executed\s+(\d+)\s+tests?,\s+with\s+(\d+)\s+failures?",
        re.IGNORECASE,
    )
    summaries = list(summary_pattern.finditer(log_text))
    issues = []
    all_tests_summary = re.search(
        r"Test Suite ['\"]All tests['\"]\s+(?:passed|failed)\b",
        log_text,
        re.IGNORECASE,
    )
    aggregate_summary = None
    if not summaries:
        issues.append("incomplete")
    elif len(summaries) == 1:
        aggregate_summary = summaries[0]
    elif all_tests_summary and summaries[-1].start() > all_tests_summary.start():
        aggregate_summary = summaries[-1]
    else:
        issues.append("incomplete")
    total = int(aggregate_summary.group(1)) if aggregate_summary else None
    if aggregate_summary:
        if int(aggregate_summary.group(2)) != sum(
            case["result"] == "Failed" for case in cases
        ):
            issues.append("summary_mismatch")
    if total is not None and total != len(cases):
        issues.append("incomplete")
    if not cases or total == 0:
        issues.append("empty")
    return cases, total, sorted(set(issues))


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


def classify_test_result_failure(log_text: str, report: dict, parse_issues: list[str] | None = None) -> str:
    """Keep explicit disk and infrastructure failures ahead of partial test results."""
    environment_failure = classify_failure(log_text)
    if environment_failure in {"disk_exhaustion", "infrastructure_unavailable"}:
        return environment_failure
    issues = set(report.get("issues", [])) | set(parse_issues or [])
    if "failed" in issues:
        return "test_failure"
    if "skipped" in issues:
        return "unexpected_skip"
    if environment_failure == "test_failure":
        return "test_failure"
    if issues & {"missing", "empty", "incomplete", "unknown_result", "summary_mismatch"}:
        return "incomplete"
    return "inventory_mismatch"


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
        if "disposableSimulator" in suite and type(suite["disposableSimulator"]) is not bool:
            raise VerificationError(f"Suite {suite['name']} has an invalid disposableSimulator value")
        if suite.get("disposableSimulator") is True and suite.get("platform") != "ios-simulator":
            raise VerificationError(f"Suite {suite['name']} requires a disposable iOS simulator")
        targets = _suite_targets(suite)
        is_ui_suite = any(target["targetName"].endswith("UITests") for target in targets)
        if is_ui_suite and suite.get("disposableSimulator") is not True:
            raise VerificationError(f"UI suite {suite['name']} must use a disposable simulator")
    return document


def _plist_json(path: Path) -> dict:
    completed = subprocess.run(
        ["/usr/bin/plutil", "-convert", "json", "-o", "-", str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode:
        raise VerificationError(f"Could not parse Xcode project: {completed.stderr.strip()}")
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise VerificationError(f"Xcode project conversion returned invalid JSON: {error}") from error


def _project_file_paths(project_document: dict) -> dict[str, str]:
    objects = project_document.get("objects", {})
    root = objects.get(project_document.get("rootObject"), {})
    main_group = root.get("mainGroup")
    paths: dict[str, str] = {}
    visited: set[tuple[str, str]] = set()

    def visit(identifier: str, parent: str) -> None:
        marker = (identifier, parent)
        if marker in visited:
            return
        visited.add(marker)
        obj = objects.get(identifier, {})
        own = obj.get("path", "")
        current = os.path.normpath(os.path.join(parent, own)) if own else parent
        if obj.get("isa") == "PBXFileReference":
            file_path = obj.get("path") or obj.get("name")
            if isinstance(file_path, str):
                paths[identifier] = os.path.normpath(os.path.join(parent, file_path))
            return
        if obj.get("isa") not in {"PBXGroup", "PBXVariantGroup", "PBXFileSystemSynchronizedRootGroup"}:
            return
        for child in obj.get("children", []):
            visit(child, current)

    if isinstance(main_group, str):
        visit(main_group, "")
    for identifier, obj in objects.items():
        if obj.get("isa") == "PBXFileReference" and identifier not in paths:
            file_path = obj.get("path") or obj.get("name")
            if isinstance(file_path, str):
                paths[identifier] = os.path.normpath(file_path)
    return paths


def _suite_targets(suite: dict) -> list[dict]:
    """Read the suite's primary target and any additional target descriptors."""
    additional = suite.get("additionalTargets", [])
    if not isinstance(additional, list):
        raise VerificationError("additionalTargets must be an array")
    targets = [suite, *additional]
    native_test_plan = suite.get("testPlan") is not None
    if native_test_plan and suite.get("name") != "Modules":
        raise VerificationError("Only the Modules suite may use a native test plan")
    for target in targets:
        if (
            not isinstance(target, dict)
            or any(not isinstance(target.get(key), str) or not target[key]
                   for key in ("targetName", "targetIdentifier"))
        ):
            raise VerificationError("Each suite target requires a name and identifier")
        source_globs = target.get("sourceGlobs")
        if native_test_plan:
            if source_globs is not None:
                raise VerificationError("Native test-plan targets cannot declare sourceGlobs")
        elif (
            not isinstance(source_globs, list)
            or not source_globs
            or any(not isinstance(pattern, str) or not pattern for pattern in source_globs)
        ):
            raise VerificationError("Each source-inventoried suite target requires sourceGlobs")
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
        plan = _validate_modules_test_plan(suite, plan_path)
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
    active = []
    skipped = []
    for testable in testables:
        reference = testable.find("BuildableReference")
        if reference is None:
            raise VerificationError(f"Scheme {suite['scheme']} has a test reference without a buildable target")
        item = {
            "identifier": reference.get("BlueprintIdentifier"),
            "name": reference.get("BlueprintName"),
            "skipped": testable.get("skipped", "NO").upper() == "YES",
        }
        (skipped if item["skipped"] else active).append(item)
    expected = [
        {"identifier": target["targetIdentifier"], "name": target["targetName"], "skipped": False}
        for target in targets
    ]
    membership_key = lambda item: (item["identifier"] or "", item["name"] or "")
    if sorted(active, key=membership_key) != sorted(expected, key=membership_key) or skipped:
        raise VerificationError(
            f"Scheme {suite['scheme']} test membership differs from its required targets: "
            f"active={active}, skipped={skipped}, required={expected}"
        )

    project = _plist_json(PROJECT_PATH / "project.pbxproj")
    objects = project.get("objects", {})
    file_paths = _project_file_paths(project)
    inventories = [_target_source_inventory(root, target, objects, file_paths) for target in targets]
    owners: dict[str, str] = {}
    for inventory in inventories:
        for identity in inventory["sourceTests"] + inventory["conditionalSourceTestCandidates"]:
            if identity in owners and owners[identity] != inventory["targetIdentifier"]:
                raise VerificationError(f"Duplicate normalized test identity across targets: {identity}")
            owners[identity] = inventory["targetIdentifier"]
    return {
        "scheme": suite["scheme"],
        "targetName": suite["targetName"],
        "targetIdentifier": suite["targetIdentifier"],
        "targets": inventories,
        **{
            key: sorted({value for inventory in inventories for value in inventory[key]})
            for key in ("sourceFiles", "sourceTests", "conditionalSourceTestCandidates")
        },
    }


def _validate_modules_test_plan(suite: dict, path: Path) -> dict:
    """Bind the checked-in Modules plan to the required targets and Debug locale."""
    if suite.get("testPlan") != "ModulesNative" or suite.get("testPlanPath") != "ModulesNative.xctestplan":
        raise VerificationError("Unexpected Modules test plan identity")
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise VerificationError(f"Could not read Modules test plan: {error}") from error
    if not isinstance(document, dict) or document.get("version") != 1:
        raise VerificationError("Modules test plan has an unsupported document format")
    default_options = document.get("defaultOptions")
    if (
        not isinstance(default_options, dict)
        or any(key in default_options for key in ("selectedTests", "skippedTests", "testFilters"))
    ):
        raise VerificationError("Modules test plan has unsupported default test filters")
    targets = _suite_targets(suite)
    expected = {
        target["targetName"]: target["targetIdentifier"]
        for target in targets
    }
    configured = document.get("testTargets")
    if not isinstance(configured, list):
        raise VerificationError("Modules test plan has no testTargets array")
    observed = {}
    for item in configured:
        if not isinstance(item, dict) or not isinstance(item.get("target"), dict):
            raise VerificationError("Modules test plan has a malformed target")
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
            raise VerificationError("Modules test plan target identity or options are invalid")
        if item.get("skippedTests") != [] or item.get("selectedTests") not in (None, []):
            raise VerificationError(f"Modules test plan filters {name}")
        observed[name] = identifier
    if observed != expected:
        raise VerificationError("Modules test plan targets differ from the required bundle targets")
    parallelizable = {
        item["target"]["name"]: item["parallelizable"] for item in configured
    }
    if parallelizable != {name: name == "PokedexCoreTests" for name in expected}:
        raise VerificationError("Modules test plan changed target parallelization")
    configurations = document.get("configurations")
    if not isinstance(configurations, list) or len(configurations) != 1:
        raise VerificationError("Modules test plan must have one Debug configuration")
    configuration = configurations[0]
    options = configuration.get("options") if isinstance(configuration, dict) else None
    if (
        not isinstance(configuration, dict)
        or configuration.get("name") != "Debug"
        or not isinstance(options, dict)
        or options.get("language") != "en"
        or options.get("region") != "US"
    ):
        raise VerificationError("Modules test plan must preserve Debug and English/US")
    return {"configuration": configuration["name"], "targets": sorted(observed)}


def _target_source_inventory(root: Path, descriptor: dict, objects: dict, file_paths: dict) -> dict:
    """Check one target's source membership and count its test declarations."""
    target = objects.get(descriptor["targetIdentifier"])
    if not isinstance(target, dict) or target.get("name") != descriptor["targetName"]:
        raise VerificationError(f"Project target identity mismatch for {descriptor['targetName']}")
    source_file_ids: set[str] = set()
    for phase_id in target.get("buildPhases", []):
        phase = objects.get(phase_id, {})
        if phase.get("isa") != "PBXSourcesBuildPhase":
            continue
        for build_file_id in phase.get("files", []):
            build_file = objects.get(build_file_id, {})
            file_ref = build_file.get("fileRef")
            if isinstance(file_ref, str):
                source_file_ids.add(file_ref)
    target_sources = {file_paths[file_ref] for file_ref in source_file_ids if file_ref in file_paths}
    expected_sources: set[str] = set()
    for pattern in descriptor["sourceGlobs"]:
        expected_sources.update(
            path.relative_to(root).as_posix()
            for path in root.glob(pattern)
            if path.is_file() and path.suffix == ".swift"
        )
    if not expected_sources:
        raise VerificationError(f"No source files matched the configured test files for {descriptor['targetName']}")
    missing_membership = sorted(expected_sources - target_sources)
    if missing_membership:
        raise VerificationError(
            f"Configured {descriptor['targetName']} test sources are missing from target membership: {missing_membership}"
        )
    source_tests: list[str] = []
    conditional_source_tests: list[str] = []
    arguments = {}
    for relative_path in sorted(expected_sources):
        arguments.update(_swift_testing_cases(_mask_non_code((root / relative_path).read_text(encoding="utf-8"))))
        required, conditional = source_test_expectations(
            (root / relative_path).read_text(encoding="utf-8")
        )
        source_tests.extend(required)
        conditional_source_tests.extend(conditional)
    if not source_tests and not conditional_source_tests:
        raise VerificationError(f"No XCTest-style test declarations were found for {descriptor['targetName']}")
    if len(set(source_tests)) != len(source_tests):
        raise VerificationError("Duplicate source test identity")
    required = sorted(source_tests)
    conditional = sorted(set(conditional_source_tests) - set(required))
    return {
        "targetName": descriptor["targetName"],
        "targetIdentifier": descriptor["targetIdentifier"],
        **({"testArguments": arguments} if arguments else {}),
        "sourceFiles": sorted(expected_sources),
        "sourceTests": required,
        "conditionalSourceTestCandidates": conditional,
        "sourceFileCount": len(expected_sources),
        "sourceDeclarationCount": len(required) + len(conditional),
        "unconditionalSourceDeclarationCount": len(required),
        "conditionalSourceCandidateCount": len(conditional),
    }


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
        self.ui_simulator_destination = ""
        self.ui_simulator_info: dict = {}
        self.ui_simulator_owner_token: str | None = None
        self.ui_simulator_owner_path = self.evidence / "inventory" / "ui-simulator-ownership.json"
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

    def _requires_disposable_ui_simulator(self) -> bool:
        return any(suite.get("disposableSimulator") is True for suite in self.configuration["suites"])

    def _modules_suite(self):
        suites = [s for s in self.configuration["suites"] if s["name"] == "Modules"]
        if len(suites) != 1:
            raise VerificationError("Expected one Modules suite")
        suite, = suites
        targets = [(t["targetName"], t["targetIdentifier"]) for t in [suite, *suite.get("additionalTargets", [])]]
        if (suite["scheme"] != "Modules" or suite["platform"] != "ios-simulator"
                or suite.get("disposableSimulator") or targets != [
                    ("PokedexCoreTests", "65401F4A2978EA91005BF4DC"),
                    ("PokedexFeaturesTests", "F59000000000000000000024"),
                    ("PokedexRenderingTests", "C5900000000000000000000E"),
                    ("PokedexUIComponentTests", "F90000000000000000000001"),
                    ("DesignSystemTests", "F80000000000000000000001")]):
            raise VerificationError("Unexpected Modules mapping")
        return suite

    def _check_modules_inputs(self, suite: dict) -> None:
        """Check the pinned inputs before and after each Modules invocation."""
        forbidden = ("PIKADEX_CAPTURE_", "PREFIRE_RENDER", "SNAPSHOT_TESTING_RECORD",
                     "PIKADEX_TEST_PROFILE", "PIKADEX_TEST_SIMULATOR")
        if any(word in key for key in os.environ for word in forbidden):
            raise VerificationError("Inherited test mode")
        device = self.simulator_info
        if (suite != self._modules_suite() or not device.get("identifier")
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
        if self._requires_disposable_ui_simulator():
            names.append("disposable_simulator_provision")
        for suite in self.configuration["suites"]:
            key = suite["name"]
            if key != "Modules":
                names.append(f"enumerate_{key}")
            if suite["platform"] == "macos":
                names.append(f"build_for_testing_{key}")
            names.append(f"execute_{key}")
        if self._requires_disposable_ui_simulator():
            names.append("disposable_simulator_cleanup")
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
                "gates": self.gates,
                "suites": self.suite_records,
            }
        )
        atomic_json(self.evidence / "manifest.json", self.manifest)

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
            "uiSimulatorOwnership": None,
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
            self._record_gate_simulator(name, record)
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
        result = self._run_recorded_simctl(
            log, ["/usr/bin/xcrun", "simctl", "list", "devices", "available", "--json"]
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

    def _record_gate_simulator(self, gate: str, record: dict) -> None:
        """Keep failure-time identity separate from the ownership record cleanup updates."""
        try:
            if gate in {"disposable_simulator_provision", "disposable_simulator_cleanup",
                        "enumerate_UserJourneyUITests", "execute_UserJourneyUITests"}:
                ownership = self._read_ui_simulator_ownership()
                device = ownership.get("device", {})
                identifier = ownership.get("deviceIdentifier")
                record["simulatorObservation"] = {
                    "kind": "disposable", "ownershipState": ownership.get("state"),
                    "device": device if identifier and device.get("identifier") == identifier else None,
                }
            elif gate.startswith(("enumerate_", "execute_")) and any(
                suite["name"] == gate.split("_", 1)[1] and suite["platform"] == "ios-simulator"
                for suite in self.configuration["suites"]
            ):
                record["simulatorObservation"] = {
                    "kind": "base", "device": dict(self.simulator_info),
                }
        except Exception as error:
            record["simulatorObservation"] = {"unavailable": type(error).__name__}

    def _record_simulator_command(
        self, log: Path, command: list[str], started: str, elapsed: float,
        timeout: int | None, outcome: str, exit_code: int | None,
    ) -> None:
        """Attach bounded command timings to the gate that issued the command."""
        try:
            if log.parent != self.evidence / "logs":
                return
            gate = self.gates.get(log.stem)
            if gate is None or gate["status"] != "running":
                return
            arguments = command.copy()
            if len(arguments) >= 8 and arguments[4:7] == ["launchctl", "setenv", "PIKADEX_TEST_PROFILE_TOKEN"]:
                arguments[7] = "<redacted>"
            commands = gate.setdefault("simulatorCommands", [])
            if len(commands) >= 16:
                commands.pop(0)
                gate["simulatorCommandsEvicted"] = gate.get("simulatorCommandsEvicted", 0) + 1
            commands.append({
                "command": arguments, "startedAt": started, "finishedAt": utc_now(),
                "elapsedSeconds": elapsed, "timeoutSeconds": timeout,
                "outcome": outcome, "exitCode": exit_code,
            })
        except Exception as error:
            print(f"Simulator command metadata unavailable ({type(error).__name__})", file=sys.stderr)

    def _run_recorded_simctl(
        self, log: Path, command: list[str], timeout: int | None = None,
    ) -> subprocess.CompletedProcess[str]:
        started = utc_now()
        clock_start = time.monotonic()
        outcome = "unavailable"
        exit_code = None
        try:
            options = {"timeout": timeout} if timeout is not None else {}
            result = subprocess.run(command, capture_output=True, text=True, check=False, **options)
            outcome = "completed"
            exit_code = result.returncode
            return result
        except (OSError, subprocess.TimeoutExpired) as error:
            outcome = "timed_out" if isinstance(error, subprocess.TimeoutExpired) else "launch_error"
            raise
        finally:
            self._record_simulator_command(
                log, command, started, time.monotonic() - clock_start, timeout, outcome, exit_code
            )

    def _run_simulator_command(self, arguments: list[str], log: Path, timeout: int = 180) -> str:
        command = ["/usr/bin/xcrun", "simctl", *arguments]
        try:
            result = self._run_recorded_simctl(log, command, timeout)
        except (OSError, subprocess.TimeoutExpired) as error:
            with log.open("a", encoding="utf-8") as output:
                output.write(f"$ {' '.join(command)}\n{type(error).__name__}: {error}\n")
            raise GateFailure(
                f"Simulator command could not complete: {type(error).__name__}: {error}",
                2,
                "infrastructure_unavailable",
            ) from error
        with log.open("a", encoding="utf-8") as output:
            output.write(f"$ {' '.join(command)}\n")
            output.write(result.stdout)
            output.write(result.stderr)
        if result.returncode:
            raise GateFailure(
                f"Simulator command exited with status {result.returncode}: {' '.join(command)}",
                result.returncode,
                "infrastructure_unavailable",
            )
        return result.stdout

    def _check_ui_separation(self, record: dict) -> None:
        identifier = record.get("deviceIdentifier")
        if (not record.get("ownerToken") or identifier != record["device"].get("identifier")
                or identifier and identifier in (self.simulator_info.get("identifier"),
                                                 record["templateSimulator"]["identifier"])):
            raise VerificationError("Overlapping simulator ownership")

    def _write_ui_simulator_ownership(self, record: dict) -> None:
        parent = self.ui_simulator_owner_path.parent
        if parent.is_symlink() or self.ui_simulator_owner_path.is_symlink():
            raise VerificationError("Disposable simulator ownership evidence cannot use symbolic links")
        parent.mkdir(parents=True, exist_ok=True)
        atomic_json(self.ui_simulator_owner_path, record)
        self.manifest["uiSimulatorOwnership"] = {
            "path": str(self.ui_simulator_owner_path.relative_to(self.evidence)),
            "ownerToken": record.get("ownerToken"),
            "state": record.get("state"),
            "deviceIdentifier": record.get("deviceIdentifier"),
        }
        self._write_manifest()

    def _read_ui_simulator_ownership(self) -> dict:
        path = self.ui_simulator_owner_path
        if path.is_symlink() or path.parent.is_symlink():
            raise VerificationError("Disposable simulator ownership evidence is a symbolic link")
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise VerificationError(f"Disposable simulator ownership evidence is unreadable: {error}") from error
        if not isinstance(record, dict) or record.get("schemaVersion") != 2:
            raise VerificationError("Disposable simulator ownership evidence has an invalid schema")
        manifest_record = self.manifest.get("uiSimulatorOwnership")
        if (
            not isinstance(manifest_record, dict)
            or manifest_record.get("path") != str(path.relative_to(self.evidence))
            or manifest_record.get("ownerToken") != record.get("ownerToken")
            or manifest_record.get("state") != record.get("state")
            or manifest_record.get("deviceIdentifier") != record.get("deviceIdentifier")
            or self.ui_simulator_owner_token != record.get("ownerToken")
            or record.get("verificationRoot") != str(self.root)
        ):
            raise VerificationError("Disposable simulator ownership evidence does not match this verifier run")
        workflow_identity = getattr(self, "_workflow_identity", None)
        if callable(workflow_identity) and record.get("workflowIdentity") != workflow_identity():
            raise VerificationError("Disposable simulator ownership evidence belongs to another workflow attempt")
        self._check_ui_separation(record)
        return record

    def _simulator_inventory(self, log: Path) -> dict:
        output = self._run_simulator_command(["list", "devices", "--json"], log)
        try:
            inventory = json.loads(output)
        except json.JSONDecodeError as error:
            raise GateFailure(f"Simulator inventory is invalid JSON: {error}", 2, "infrastructure_unavailable") from error
        if not isinstance(inventory, dict) or not isinstance(inventory.get("devices"), dict):
            raise GateFailure("Simulator inventory does not contain a devices map", 2, "infrastructure_unavailable")
        return inventory

    @staticmethod
    def _devices_with_identifier(inventory: dict, identifier: str) -> list[tuple[str, dict]]:
        matches = []
        for runtime, devices in inventory.get("devices", {}).items():
            if not isinstance(devices, list):
                continue
            matches.extend(
                (runtime, device)
                for device in devices
                if isinstance(device, dict) and device.get("udid") == identifier
            )
        return matches

    @staticmethod
    def _simulator_inventory_identities(inventory: dict) -> list[dict]:
        devices_by_runtime = inventory.get("devices")
        if not isinstance(devices_by_runtime, dict):
            raise GateFailure("Simulator inventory does not contain a devices map", 2, "infrastructure_unavailable")

        identities = []
        seen_identifiers = set()
        for runtime, devices in devices_by_runtime.items():
            if not isinstance(runtime, str) or not isinstance(devices, list):
                raise GateFailure("Simulator inventory contains an invalid runtime entry", 2, "infrastructure_unavailable")
            for device in devices:
                if not isinstance(device, dict):
                    raise GateFailure("Simulator inventory contains an invalid device entry", 2, "infrastructure_unavailable")
                identifier = device.get("udid")
                name = device.get("name")
                device_type = device.get("deviceTypeIdentifier")
                if not all(isinstance(value, str) and value for value in (identifier, name, device_type)):
                    raise GateFailure("Simulator inventory contains an incomplete device identity", 2, "infrastructure_unavailable")
                try:
                    identifier_key = str(uuid.UUID(identifier))
                except ValueError as error:
                    raise GateFailure("Simulator inventory contains an invalid device identifier", 2, "infrastructure_unavailable") from error
                if identifier_key in seen_identifiers:
                    raise GateFailure("Simulator inventory contains duplicate device identifiers", 2, "simulator_identity")
                seen_identifiers.add(identifier_key)
                identities.append(
                    {
                        "identifier": identifier,
                        "identifierKey": identifier_key,
                        "name": name,
                        "runtime": runtime,
                        "deviceTypeIdentifier": device_type,
                    }
                )
        return identities

    def _recover_disposable_ui_simulator_creation(self, record: dict, log: Path) -> str:
        device_record = record.get("device")
        baseline = record.get("preexistingDevices")
        if not isinstance(device_record, dict) or not isinstance(baseline, list):
            raise GateFailure("Disposable simulator creation evidence is incomplete", 2, "simulator_ownership_incomplete")
        expected = (
            device_record.get("name"),
            device_record.get("runtime"),
            device_record.get("deviceTypeIdentifier"),
        )
        if not all(isinstance(value, str) and value for value in expected):
            raise GateFailure("Disposable simulator creation intent is incomplete", 2, "simulator_ownership_incomplete")

        baseline_identifiers = set()
        for identity in baseline:
            if not isinstance(identity, dict):
                raise GateFailure("Disposable simulator baseline inventory is invalid", 2, "simulator_ownership_incomplete")
            identifier = identity.get("identifier")
            if not all(
                isinstance(identity.get(key), str) and identity[key]
                for key in ("identifier", "name", "runtime", "deviceTypeIdentifier")
            ):
                raise GateFailure("Disposable simulator baseline identity is incomplete", 2, "simulator_ownership_incomplete")
            try:
                identifier_key = str(uuid.UUID(identifier))
            except ValueError as error:
                raise GateFailure("Disposable simulator baseline identifier is invalid", 2, "simulator_ownership_incomplete") from error
            if identifier_key in baseline_identifiers:
                raise GateFailure("Disposable simulator baseline contains duplicate identifiers", 2, "simulator_ownership_incomplete")
            baseline_identifiers.add(identifier_key)
            if identity["name"] == expected[0]:
                raise GateFailure("Disposable simulator name was already present before creation", 2, "simulator_ownership_incomplete")

        identities = self._simulator_inventory_identities(self._simulator_inventory(log))
        same_name = [identity for identity in identities if identity["name"] == expected[0]]
        candidates = [
            identity
            for identity in same_name
            if identity["runtime"] == expected[1]
            and identity["deviceTypeIdentifier"] == expected[2]
            and identity["identifierKey"] not in baseline_identifiers
        ]
        if len(same_name) != 1 or len(candidates) != 1:
            raise GateFailure(
                f"Disposable simulator creation resolved to {len(candidates)} exact new devices and {len(same_name)} name matches; leaving devices untouched",
                2,
                "simulator_ownership_incomplete",
            )

        candidate = candidates[0]
        retained_identifier = record.get("deviceIdentifier")
        if retained_identifier:
            try:
                retained_key = str(uuid.UUID(retained_identifier))
            except (ValueError, TypeError) as error:
                raise GateFailure("Retained disposable simulator identifier is invalid", 2, "simulator_ownership_incomplete") from error
            if retained_key != candidate["identifierKey"]:
                raise GateFailure("Simulator inventory does not match the retained creation identifier", 2, "simulator_ownership_incomplete")

        record["deviceIdentifier"] = candidate["identifier"]
        record["device"]["identifier"] = candidate["identifier"]
        record["state"] = "created"
        record["recoveredAt"] = utc_now()
        self._check_ui_separation(record)
        self.ui_simulator_info = dict(record["device"])
        self.ui_simulator_destination = f"platform=iOS Simulator,id={candidate['identifier']}"
        self._write_ui_simulator_ownership(record)
        return candidate["identifier"]

    def _verify_owned_simulator_identity(self, record: dict, inventory: dict, require_booted: bool) -> dict:
        identifier = record.get("deviceIdentifier")
        device_record = record.get("device")
        if not isinstance(identifier, str) or not isinstance(device_record, dict):
            raise GateFailure("Disposable simulator identity is incomplete; refusing simulator operations", 2, "simulator_identity")
        matches = self._devices_with_identifier(inventory, identifier)
        if len(matches) != 1:
            raise GateFailure(
                f"Disposable simulator identifier resolved to {len(matches)} devices; refusing simulator operations",
                2,
                "simulator_identity",
            )
        runtime, device = matches[0]
        if (
            runtime != device_record.get("runtime")
            or device.get("name") != device_record.get("name")
            or device.get("deviceTypeIdentifier") != device_record.get("deviceTypeIdentifier")
        ):
            raise GateFailure("Disposable simulator identity no longer matches its retained creation record", 2, "simulator_identity")
        if require_booted and device.get("state") != "Booted":
            raise GateFailure("Disposable simulator is not booted", 2, "infrastructure_unavailable")
        return device

    def _provision_disposable_ui_simulator(self, log: Path) -> None:
        if not self._requires_disposable_ui_simulator():
            return
        if self.ui_simulator_owner_path.exists() or self.ui_simulator_owner_path.is_symlink():
            raise GateFailure("Disposable simulator ownership evidence already exists", 2, "simulator_identity")
        template = self.simulator_info
        if not all(isinstance(template.get(key), str) and template[key] for key in (
            "identifier", "name", "runtime", "deviceTypeIdentifier"
        )):
            raise GateFailure("Resolved catalog simulator is missing the runtime or device type", 2, "simulator_identity")

        name = f"PikaDex Test Disposable {uuid.uuid4()}"
        preexisting_devices = self._simulator_inventory_identities(self._simulator_inventory(log))
        if any(identity["name"] == name for identity in preexisting_devices):
            raise GateFailure("Disposable simulator name already exists before creation", 2, "simulator_identity")

        owner_token = str(uuid.uuid4())
        self.ui_simulator_owner_token = owner_token
        workflow_identity = getattr(self, "_workflow_identity", None)
        record = {
            "schemaVersion": 2,
            "verificationRoot": str(self.root),
            "ownerToken": owner_token,
            "workflowIdentity": workflow_identity() if callable(workflow_identity) else None,
            "task": self.manifest.get("task"),
            "templateSimulator": dict(template),
            "device": {
                "name": name,
                "identifier": None,
                "runtime": template["runtime"],
                "deviceTypeIdentifier": template["deviceTypeIdentifier"],
            },
            "deviceIdentifier": None,
            "preexistingDevices": preexisting_devices,
            "state": "creating",
            "createdAt": utc_now(),
        }
        self._write_ui_simulator_ownership(record)

        try:
            output = self._run_simulator_command(
                ["create", name, template["deviceTypeIdentifier"], template["runtime"]],
                log,
                timeout=300,
            )
            identifiers = [line.strip() for line in output.splitlines() if line.strip()]
            if len(identifiers) != 1:
                raise GateFailure("Simulator creation did not return exactly one device identifier", 2, "simulator_identity")
            try:
                reported_identifier = str(uuid.UUID(identifiers[0]))
            except ValueError as error:
                raise GateFailure("Simulator creation returned an invalid device identifier", 2, "simulator_identity") from error
            identifier = self._recover_disposable_ui_simulator_creation(record, log)
            if str(uuid.UUID(identifier)) != reported_identifier:
                raise GateFailure("Simulator creation output does not match the created device identity", 2, "simulator_identity")
        except GateFailure as creation_error:
            if record.get("state") == "creating":
                try:
                    self._recover_disposable_ui_simulator_creation(record, log)
                except GateFailure as recovery_error:
                    raise GateFailure(
                        f"{creation_error}; simulator ownership recovery failed: {recovery_error}",
                        2,
                        "simulator_creation_unresolved",
                    ) from creation_error
            raise

        self._run_simulator_command(["boot", identifier], log)
        self._run_simulator_command(["bootstatus", identifier, "-b"], log, timeout=600)
        self._verify_owned_simulator_identity(record, self._simulator_inventory(log), require_booted=True)
        # CoreSimulator inventory verifies this device; launchd does not retain SIMULATOR_UDID.
        for key, value in (
            ("PIKADEX_TEST_PROFILE", "isolated"),
            ("PIKADEX_TEST_PROFILE_TOKEN", owner_token),
            ("PIKADEX_TEST_SIMULATOR_UDID", identifier),
            ("PIKADEX_TEST_SIMULATOR_NAME", name),
        ):
            self._run_simulator_command(["spawn", identifier, "launchctl", "setenv", key, value], log)
            observed = self._run_simulator_command(["spawn", identifier, "launchctl", "getenv", key], log).strip()
            if observed != value:
                raise GateFailure(f"Simulator did not retain {key}", 2, "simulator_identity")
        record["state"] = "booted"
        self._write_ui_simulator_ownership(record)

    def _cleanup_disposable_ui_simulator(self, log: Path) -> None:
        if not self._requires_disposable_ui_simulator():
            return
        owner_path = self.ui_simulator_owner_path
        ownership_pointer = self.manifest.get("uiSimulatorOwnership")
        provision_status = self.gates.get("disposable_simulator_provision", {}).get("status")
        if not owner_path.exists() and not owner_path.is_symlink():
            if provision_status in {"running", "passed"} or ownership_pointer is not None:
                raise GateFailure(
                    "Disposable simulator creation was started but retained ownership proof is missing; simulator was left untouched",
                    2,
                    "simulator_ownership_missing",
                )
            return

        record = self._read_ui_simulator_ownership()
        state = record.get("state")
        if state not in {"creating", "created", "booted", "deleting", "deleted"}:
            raise GateFailure(
                "Disposable simulator ownership state is invalid; simulator was left untouched",
                2,
                "simulator_ownership_invalid",
            )
        if state == "creating":
            self._recover_disposable_ui_simulator_creation(record, log)
            state = record.get("state")
        if not record.get("deviceIdentifier"):
            raise GateFailure(
                "Disposable simulator creation outcome is incomplete; simulator was left untouched",
                2,
                "simulator_ownership_incomplete",
            )
        if state == "deleted":
            remaining = self._devices_with_identifier(self._simulator_inventory(log), record["deviceIdentifier"])
            if remaining:
                raise GateFailure(
                    "Ownership evidence marks the disposable simulator deleted, but it is still present",
                    2,
                    "simulator_identity",
                )
            return

        inventory = self._simulator_inventory(log)
        identifier = record["deviceIdentifier"]
        matches = self._devices_with_identifier(inventory, identifier)
        if not matches and state == "deleting":
            record["state"] = "deleted"
            record["deletedAt"] = utc_now()
            self._write_ui_simulator_ownership(record)
            return
        self._verify_owned_simulator_identity(record, inventory, require_booted=False)
        record["state"] = "deleting"
        record["deleteStartedAt"] = utc_now()
        self._write_ui_simulator_ownership(record)
        self._run_simulator_command(["delete", identifier], log, timeout=300)
        remaining = self._devices_with_identifier(self._simulator_inventory(log), identifier)
        if remaining:
            raise GateFailure("Disposable simulator remains after deletion; retained ownership proof is preserved", 2, "simulator_cleanup")
        record["state"] = "deleted"
        record["deletedAt"] = utc_now()
        self._write_ui_simulator_ownership(record)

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
            "DatabasePipelineTests": "Xcode enumeration/build use pinned package resolution; the actual xctest process runs through run-xctest-bundle-with-network-denied",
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
        test_plan = ["-testPlan", "ModulesNative"] if scheme == "Modules" and action == "test" else []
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
            *([] if scheme == "UserJourneyUITests" else ["CODE_SIGNING_ALLOWED=NO"]),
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
            if require_app_bundle and not bundles:
                raise GateFailure("Pokedex.app does not contain the bundled PokedexCore catalog pair", 2)
            for bundle in sorted(bundles):
                self._inspect_app_catalog_resources(bundle)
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

    def _enumerate_suite(self, suite: dict, log: Path) -> None:
        name = suite["name"]
        if suite["platform"] == "ios-simulator":
            if suite.get("disposableSimulator") is True:
                destination = self.ui_simulator_destination
                simulator = self.ui_simulator_info
                if not destination or not simulator:
                    raise GateFailure("Disposable UI simulator was not provisioned before test enumeration", 2, "simulator_identity")
            else:
                destination = self.simulator_destination
                simulator = self.simulator_info
        else:
            destination = "platform=macOS,arch=arm64"
            simulator = None
        output_path = self.evidence / "inventory" / f"{name}-enumeration.json"
        output_path.parent.mkdir(parents=True, exist_ok=True)
        action = "test"
        if suite.get("disposableSimulator") is True:
            self._require_process(self._xcode_build_args(suite["scheme"], destination, "build-for-testing"), log)
            self._verify_packaged_candidate(log, suite["platform"], require_app_bundle=True)
            action = "test-without-building"
        args = self._xcode_build_args(suite["scheme"], destination, action) + [
            "-enumerate-tests",
            "-test-enumeration-style",
            "hierarchical",
            "-test-enumeration-format",
            "json",
            "-test-enumeration-output-path",
            str(output_path),
        ]
        if name == "Modules":
            self._check_modules_inputs(suite)
            self._require_process(args, log, dict(os.environ, TEST_RUNNER_TZ="UTC"))
            self._check_modules_inputs(suite)
        else:
            self._require_process(args, log)
        try:
            raw = json.loads(output_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise GateFailure(f"Xcode did not produce valid compiled test enumeration JSON for {name}: {error}", 2)
        executable = extract_enumerated_tests(raw, self.suite_records[name].get("targets"))
        declared = self.suite_records[name]["sourceTests"]
        reconciliation = reconcile_source_and_enumeration(
            declared,
            executable,
            self.suite_records[name].get("conditionalSourceTestCandidates", []),
        )
        targets = self.suite_records[name].get("targets", [])
        targets_passed = reconcile_target_enumeration(targets, executable)
        reconciliation["passed"] = reconciliation["passed"] and targets_passed
        inventory = {
            "suite": name,
            "scheme": suite["scheme"],
            "targetName": suite["targetName"],
            "targetIdentifier": suite["targetIdentifier"],
            "platform": suite["platform"],
            "simulator": simulator,
            "targets": targets,
            "sourceFiles": self.suite_records[name].get("sourceFiles", []),
            "sourceTests": declared,
            "conditionalSourceTestCandidates": self.suite_records[name].get("conditionalSourceTestCandidates", []),
            "sourceExpectationIsReconciliationOnly": True,
            "executableIdentitySource": "xcodebuild -enumerate-tests -test-enumeration-format json",
            "sourceDeclarationCount": reconciliation["sourceDeclarationCount"],
            "compiledExecutableCount": len(executable),
            "compiledExecutableTests": sorted(executable),
            "sourceReconciliation": reconciliation,
        }
        atomic_json(self.evidence / "inventory" / f"{name}.json", inventory)
        self.suite_records[name].update(inventory)
        if not reconciliation["passed"]:
            raise GateFailure(
                f"Compiled Xcode inventory does not match source expectations for {name}",
                2,
                "inventory_mismatch",
            )
        if suite["platform"] == "ios-simulator":
            self._verify_packaged_candidate(log, suite["platform"])
        atomic_json(self.evidence / "provenance.json", self.provenance)
        self._write_manifest()

    def _build_for_testing(self, suite: dict, log: Path) -> None:
        self._require_process(
            self._xcode_build_args(suite["scheme"], "platform=macOS,arch=arm64", "build-for-testing"),
            log,
        )
        self._verify_packaged_candidate(log, suite["platform"])

    def _disposable_ui_test_environment(self) -> dict:
        token = self.ui_simulator_owner_token
        simulator = self.ui_simulator_info
        if not isinstance(token, str) or not token:
            raise GateFailure("Disposable UI simulator has no valid profile token", 2, "simulator_identity")
        try:
            uuid.UUID(token)
        except ValueError as error:
            raise GateFailure("Disposable UI simulator has no valid profile token", 2, "simulator_identity") from error
        if not isinstance(simulator, dict) or not all(
            isinstance(simulator.get(key), str) and simulator[key]
            for key in ("identifier", "name")
        ):
            raise GateFailure("Disposable UI simulator identity is incomplete", 2, "simulator_identity")

        test_environment = os.environ.copy()
        test_environment.update(
            {
                "PIKADEX_TEST_PROFILE": "isolated",
                "PIKADEX_TEST_PROFILE_TOKEN": token,
                "PIKADEX_TEST_SIMULATOR_UDID": simulator["identifier"],
                "PIKADEX_TEST_SIMULATOR_NAME": simulator["name"],
            }
        )
        return test_environment

    def _execute_suite(self, suite: dict, log: Path) -> None:
        """Run one suite and retain structured results, including partial failures."""
        name = suite["name"]
        inventory = self.suite_records[name]
        expected = inventory.get("compiledExecutableTests", [])
        if suite["platform"] == "ios-simulator":
            destination = (
                self.ui_simulator_destination
                if suite.get("disposableSimulator") is True
                else self.simulator_destination
            )
            if not destination:
                raise GateFailure("Required iOS simulator destination is unavailable", 2, "simulator_identity")
            result_bundle = self.evidence / "results" / f"{name}.xcresult"
            result_bundle.parent.mkdir(parents=True, exist_ok=True)
            action = "test-without-building" if suite.get("disposableSimulator") is True else "test"
            args = self._xcode_build_args(suite["scheme"], destination, action) + [
                "-resultBundlePath",
                str(result_bundle),
                "-collect-test-diagnostics",
                "never",
            ]
            inventory["executionStarted"] = True
            self._write_manifest()
            test_environment = None
            if name == "Modules":
                self._check_modules_inputs(suite)
                test_environment = dict(os.environ, TEST_RUNNER_TZ="UTC")
            if suite.get("disposableSimulator") is True:
                test_environment = self._disposable_ui_test_environment()
            code = self._run_process(args, log, env=test_environment)
            log_text = log.read_text(encoding="utf-8", errors="replace")
            bundle_available = result_bundle.is_dir()
            tests_json = self._export_xcresult(result_bundle, "tests", name, log)
            summary_json = self._export_xcresult(result_bundle, "summary", name, log)
            if name == "Modules":
                expected_context = _modules_native_expected_context(
                    self.suite_records.get(name, {}), self.simulator_info
                )
                native_evidence = _modules_native_result_evidence(
                    tests_json, summary_json, inventory.get("targets", []), expected_context
                )
                structured = {
                    "suite": name,
                    "resultSource": "xcresult",
                    "executionMode": "native-test-plan",
                    "testPlan": suite.get("testPlan"),
                    "selectedTargets": sorted(
                        target.get("targetName", "")
                        for target in inventory.get("targets", [])
                    ),
                    "xcodebuildExitCode": code,
                    "xcresultBundleAvailable": bundle_available,
                    "xcresultTestsExported": tests_json is not None,
                    "xcresultSummaryExported": summary_json is not None,
                    "nativeEvidence": native_evidence,
                }
                atomic_json(self.evidence / "results" / f"{name}-structured-results.json", structured)
                inventory["executionStarted"] = True
                inventory["resultVerification"] = structured
                self._write_manifest()
                if code or not native_evidence["valid"]:
                    issues = native_evidence["issues"]
                    if code:
                        command_failure = classify_test_result_failure(log_text, {"issues": []})
                        if command_failure != "inventory_mismatch":
                            issue_kind = command_failure
                        elif native_evidence["explicitFailure"]:
                            issue_kind = "test_failure"
                        elif native_evidence["explicitSkip"]:
                            issue_kind = "unexpected_skip"
                        else:
                            issue_kind = command_failure
                    elif native_evidence["explicitFailure"]:
                        issue_kind = "test_failure"
                    elif native_evidence["explicitSkip"]:
                        issue_kind = "unexpected_skip"
                    else:
                        issue_kind = "evidence_invalid"
                    raise GateFailure(
                        f"{name} native test-plan evidence is incomplete or unsuccessful: {issues}",
                        code or 1,
                        issue_kind,
                    )
                self._check_modules_inputs(suite)
                return
            xcresult = _validate_xcresult_evidence(tests_json, summary_json, expected, inventory.get("targets"))
            xcresult_fields, _ = _xcresult_record_state(xcresult, bundle_available)
            parse_issues = xcresult["parseIssues"]
            fallback_notes = []
            xcresult_evidence_issues = xcresult_fields["xcresultEvidenceIssues"]
            cases = xcresult["cases"]
            cases_from_xcresult = bool(cases)
            xcresult_summary_count = xcresult["summaryCount"]
            reported_total = xcresult_summary_count
            total_from_xcresult = xcresult_summary_count is not None
            xcresult_evidence_valid = xcresult_fields["xcresultEvidenceValid"]
            log_cases, log_total, log_parse_issues = parse_xctest_log(log_text)
            if not cases:
                cases = log_cases
                fallback_notes.append("Test case results were read from the full xcodebuild log.")
                if not log_cases:
                    parse_issues.extend(log_parse_issues)
            if reported_total is None:
                reported_total = log_total
                fallback_notes.append("The executed test count was read from the full xcodebuild log.")
                if log_total is None:
                    parse_issues.extend(log_parse_issues)
            if cases_from_xcresult and total_from_xcresult:
                report = xcresult["verification"]
            else:
                report = reconcile_results(expected, cases, reported_total)
                if not xcresult_evidence_valid:
                    report["issues"] = sorted(set(report["issues"] + ["evidence_invalid"]))
                    report["passed"] = False
            record_target_results(inventory.get("targets", []), cases, report)
            report["logParseIssues"] = parse_issues
            results_reconciled = report["passed"]
            structured = {
                "suite": name,
                "resultSource": "xcresult" if cases_from_xcresult and total_from_xcresult else "mixed" if cases_from_xcresult or total_from_xcresult else "xcodebuild-log",
                "caseIdentitySource": "xcresult" if cases_from_xcresult else "xcodebuild-log",
                "reportedTotalSource": "xcresult" if total_from_xcresult else "xcodebuild-log",
                "xcodebuildExitCode": code,
                "fallbackNotes": fallback_notes,
                "verification": report,
                **xcresult_fields,
            }
            atomic_json(self.evidence / "results" / f"{name}-structured-results.json", structured)
            inventory["resultVerification"] = structured
            self._write_manifest()
            if code or not report["passed"] or not xcresult_evidence_valid:
                issue_kind = classify_test_result_failure(log_text, report, parse_issues)
                if not code and xcresult_evidence_issues and issue_kind not in {
                    "disk_exhaustion",
                    "infrastructure_unavailable",
                    "test_failure",
                    "unexpected_skip",
                }:
                    issue_kind = "evidence_invalid"
                elif code and results_reconciled and issue_kind == "inventory_mismatch":
                    issue_kind = "incomplete"
                raise GateFailure(
                    f"{name} results or required xcresult evidence are incomplete: {report['issues'] + parse_issues + xcresult_evidence_issues}",
                    code or 1,
                    issue_kind,
                )
            if name == "Modules":
                devices = tests_json.get("devices", [])
                if (len(devices) != 1 or devices[0].get("deviceId") != self.simulator_info["identifier"]
                        or devices[0].get("osBuildNumber") != "24A434"):
                    raise VerificationError("Unexpected Modules execution device")
                self._check_modules_inputs(suite)
            if suite.get("disposableSimulator") is True:
                self._verify_installed_ui_catalog(log)
        else:
            bundle = self.derived_data / "Build" / "Products" / "Debug" / "DatabasePipelineTests.xctest"
            if not bundle.exists():
                raise GateFailure("DatabasePipelineTests.xctest bundle is missing after build-for-testing", 2, "incomplete")
            test_log = self.evidence / "logs" / f"{name}-xctest.log"
            environment = os.environ.copy()
            profile_directory = self.work / "Profiles"
            profile_directory.mkdir(parents=True, exist_ok=True)
            environment["LLVM_PROFILE_FILE"] = str(profile_directory / f"{name}-%p.profraw")
            inventory["executionStarted"] = True
            inventory["networkIsolation"] = str(NETWORK_DENIED_XCTEST_RUNNER.relative_to(REPOSITORY_ROOT))
            self._write_manifest()
            code = self._run_process([str(NETWORK_DENIED_XCTEST_RUNNER), str(bundle)], test_log, environment)
            text = test_log.read_text(encoding="utf-8", errors="replace")
            cases, reported_total, parse_issues = parse_xctest_log(text)
            report = reconcile_results(expected, cases, reported_total)
            record_target_results(inventory.get("targets", []), cases, report)
            report["logParseIssues"] = parse_issues
            structured = {
                "suite": name,
                "resultSource": "xctest-log",
                "xctestExitCode": code,
                "networkIsolation": "run-xctest-bundle-with-network-denied -> run-with-network-denied -> sandbox-exec",
                "verification": report,
            }
            atomic_json(self.evidence / "results" / f"{name}-structured-results.json", structured)
            inventory["resultVerification"] = structured
            self._write_manifest()
            if code or not report["passed"]:
                issue = classify_test_result_failure(text, report, parse_issues)
                if code and report["passed"] and issue == "inventory_mismatch":
                    issue = "incomplete"
                raise GateFailure(
                    f"Network-isolated XCTest result did not reconcile for {name}: {report['issues'] + parse_issues}",
                    code or 1,
                    issue,
                )
            self.suite_records[name]["resultVerification"] = report
        atomic_json(self.evidence / "provenance.json", self.provenance)
        self._write_manifest()

    @staticmethod
    def _installed_extension_catalogs(bundle: Path) -> list[dict]:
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
                    raise GateFailure(f"Cannot inspect installed binary {binary.name}", 2, "candidate_binding")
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

    def _verify_installed_ui_catalog(self, log: Path) -> None:
        identifier = self.ui_simulator_info["identifier"]
        installed = self._run_simulator_command(
            ["get_app_container", identifier, "com.danielbyon.pokepedia", "app"], log
        ).strip()
        bundle = Path(installed)
        if not bundle.is_absolute() or bundle.suffix != ".app":
            raise GateFailure("Simulator returned an invalid installed app path", 2, "candidate_binding")
        resource = bundle / "Frameworks/PokedexCore.framework/Pokedex.sqlite"
        expected = self._require_validated_candidate_hash()
        observed = sha256_file(resource) if resource.is_file() and not resource.is_symlink() else None
        self.provenance["installedUICatalog"] = {
            "simulator": identifier, "path": str(resource), "sha256": observed, "expectedSHA256": expected,
        }
        atomic_json(self.evidence / "provenance.json", self.provenance)
        if observed != expected:
            raise GateFailure("Installed app catalog differs from the verified candidate", 2, "candidate_binding")
        self.provenance["installedUICatalog"]["extensions"] = self._installed_extension_catalogs(bundle)
        self._inspect_app_catalog_resources(bundle)
        atomic_json(self.evidence / "provenance.json", self.provenance)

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
        atomic_json(destination, document)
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
        result_path = self.evidence / "results" / f"{name}-structured-results.json"
        tests_path = self.evidence / "results" / f"{name}-tests.json"
        summary_path = self.evidence / "results" / f"{name}-summary.json"
        missing = []
        if not bundle_path.is_dir():
            missing.append(f"results/{name}.xcresult")
        for path in (result_path, tests_path, summary_path):
            if not path.is_file():
                missing.append(path.relative_to(self.evidence).as_posix())

        invalid = []
        if not all(path.is_file() for path in (result_path, tests_path, summary_path)):
            return missing, invalid
        try:
            structured = json.loads(result_path.read_text(encoding="utf-8"))
            tests_document = json.loads(tests_path.read_text(encoding="utf-8"))
            summary_document = json.loads(summary_path.read_text(encoding="utf-8"))
            if name == "Modules":
                targets = self.suite_records.get(name, {}).get("targets", [])
                expected_context = _modules_native_expected_context(
                    self.suite_records.get(name, {}), self.simulator_info
                )
                native_evidence = _modules_native_result_evidence(
                    tests_document, summary_document, targets, expected_context
                )
                module_suite = next(
                    (item for item in self.configuration["suites"] if item["name"] == name),
                    {},
                )
                selected_targets = sorted(
                    target.get("targetName", "") for target in targets
                )
                expected_fields = {
                    "suite": name,
                    "resultSource": "xcresult",
                    "executionMode": "native-test-plan",
                    "testPlan": module_suite.get("testPlan"),
                    "selectedTargets": selected_targets,
                    "xcresultBundleAvailable": True,
                    "xcresultTestsExported": True,
                    "xcresultSummaryExported": True,
                    "nativeEvidence": native_evidence,
                    "xcodebuildExitCode": 0,
                }
                invalid.extend(
                    f"results/{name}: structured native result field {key} does not match its artifacts"
                    for key, value in expected_fields.items()
                    if not isinstance(structured, dict) or structured.get(key) != value
                )
                if not native_evidence["valid"]:
                    invalid.extend(
                        f"results/{name}: {issue}" for issue in native_evidence["issues"]
                    )
                return missing, invalid
            xcresult = _validate_xcresult_evidence(
                tests_document,
                summary_document,
                self.suite_records.get(name, {}).get("compiledExecutableTests", []),
                self.suite_records.get(name, {}).get("targets"),
            )
            _, record_issues = _xcresult_record_state(
                xcresult,
                bundle_path.is_dir(),
                structured,
                require_success=True,
            )
            invalid.extend(f"results/{name}: {issue}" for issue in record_issues)
            return missing, invalid
        except (OSError, json.JSONDecodeError, VerificationError) as error:
            invalid.append(f"results/{name}: structured xcresult evidence is invalid: {error}")
            return missing, invalid

    def _evidence_completeness(self, log: Path) -> None:
        missing = []
        invalid = []
        if self.gates.get("disposable_simulator_provision", {}).get("status") == "passed":
            record = self._read_ui_simulator_ownership()
            if record["state"] != "deleted" or self.gates["disposable_simulator_cleanup"]["status"] != "passed":
                invalid.append("disposable simulator cleanup")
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
            inventory_gate = self.gates.get(f"enumerate_{name}", {})
            execution_gate = self.gates.get(f"execute_{name}", {})
            inventory_path = self.evidence / "inventory" / f"{name}.json"
            if name != "Modules":
                if execution_gate.get("status") in {"passed", "failed"} and inventory_gate.get("status") != "passed":
                    missing.append(f"inventory/{name}.json")
                if inventory_gate.get("status") == "passed" and not inventory_path.is_file():
                    missing.append(f"inventory/{name}.json")
            if self.suite_records.get(name, {}).get("executionStarted"):
                result_path = self.evidence / "results" / f"{name}-structured-results.json"
                if suite["platform"] == "macos":
                    if not result_path.is_file():
                        missing.append(f"results/{name}-structured-results.json")
                    xctest_log = self.evidence / "logs" / f"{name}-xctest.log"
                    if not xctest_log.is_file():
                        missing.append(f"logs/{name}-xctest.log")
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
            if suite.get("disposableSimulator") is True:
                plan.append(("disposable_simulator_provision", self._provision_disposable_ui_simulator))
            if suite["name"] != "Modules":
                plan.append((f"enumerate_{suite['name']}", lambda log, suite=suite: self._enumerate_suite(suite, log)))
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
        if "disposable_simulator_cleanup" in self.gates:
            self._gate("disposable_simulator_cleanup", self._cleanup_disposable_ui_simulator)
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
