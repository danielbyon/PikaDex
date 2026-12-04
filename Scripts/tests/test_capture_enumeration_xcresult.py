"""Exercise result selection, bounded copying, and failure handling with fixtures."""

from __future__ import annotations

import importlib.util
import json
import os
import signal
import shutil
import subprocess
import sys
import tempfile
import threading
import textwrap
import time
import unittest
from pathlib import Path
from unittest.mock import patch


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
HELPER_PATH = REPOSITORY_ROOT / "Scripts" / "capture_enumeration_xcresult.py"
SPEC = importlib.util.spec_from_file_location("capture_enumeration_xcresult", HELPER_PATH)
CAPTURE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
sys.modules[SPEC.name] = CAPTURE
SPEC.loader.exec_module(CAPTURE)
from Scripts import ci_catalog_verification as CI
from Scripts import release_verification as RELEASE


class EnumerationResultSelectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="pikadex-enumeration-capture-")
        self.addCleanup(self.temporary.cleanup)
        self.workflow_environment = patch.dict(
            os.environ,
            {
                "GITHUB_REPOSITORY": "danielbyon/PikaDex",
                "GITHUB_REF": "refs/heads/diagnostic",
            },
        )
        self.workflow_environment.start()
        self.addCleanup(self.workflow_environment.stop)
        self.root = Path(self.temporary.name)
        self.build_root = self.root / "PikaDex-A2"
        self.test_logs = self.build_root / "work" / "DerivedData" / "Logs" / "Test"
        self.logs = self.build_root / "evidence" / "logs"
        self.diagnostics = self.build_root / "evidence" / "hosted-simulator-diagnostics"
        self.test_logs.mkdir(parents=True)
        self.logs.mkdir(parents=True)
        self.diagnostics.mkdir(parents=True)

    def make_bundle(self, name: str, payload: bytes) -> Path:
        bundle = self.test_logs / name
        bundle.mkdir()
        (bundle / "Info.plist").write_text("fixture bundle\n", encoding="utf-8")
        (bundle / "payload.bin").write_bytes(payload)
        return bundle

    def report_result(self, bundle: Path, exit_code: int = 0) -> None:
        (self.logs / "enumerate_Modules.log").write_text(
            "Test session results, code coverage, and logs:\n"
            f"\t{bundle}\n",
            encoding="utf-8",
        )
        (self.logs / "enumerate_Modules.exit").write_text(
            f"{exit_code}\n", encoding="utf-8"
        )

    @staticmethod
    def workflow_identity() -> dict[str, str]:
        return {
            "eventSHA": "1" * 40,
            "checkoutHead": "1" * 40,
            "checkoutTree": "2" * 40,
            "workflowSHA": "1" * 40,
            "checkoutWorkflowBlob": "3" * 40,
            "workflowRevisionBlob": "3" * 40,
            "workflowRef": "danielbyon/PikaDex/.github/workflows/ci.yml@refs/heads/diagnostic",
            "runID": "47023257448",
            "attempt": "2",
        }

    def test_workflow_identity_rejects_malformed_and_mismatched_workflow_refs(self) -> None:
        identity = self.workflow_identity()
        for invalid_reference in (
            "danielbyon/PikaDex/.github/workflows/release.yml@refs/heads/diagnostic",
            "other-owner/PikaDex/.github/workflows/ci.yml@refs/heads/diagnostic",
            "danielbyon/PikaDex/.github/workflows/ci.yml@refs/heads/other",
            "danielbyon/PikaDex/.github/workflows/ci.yml@not-a-ref",
        ):
            with self.subTest(workflow_ref=invalid_reference):
                invalid_identity = {**identity, "workflowRef": invalid_reference}
                with self.assertRaisesRegex(
                    CAPTURE.CaptureProblem,
                    "workflow_identity_(invalid|mismatch)",
                ):
                    CAPTURE._verified_workflow_identity(invalid_identity)

        for valid_ref in (
            "refs/heads/diagnostic",
            "refs/heads/diagnostic@topic",
            "refs/tags/diagnostic-v1",
            "refs/pull/57/merge",
        ):
            with self.subTest(valid_ref=valid_ref):
                with patch.dict(
                    os.environ,
                    {"GITHUB_REPOSITORY": "danielbyon/PikaDex", "GITHUB_REF": valid_ref},
                ):
                    valid_identity = {
                        **identity,
                        "workflowRef": (
                            "danielbyon/PikaDex/.github/workflows/ci.yml@" + valid_ref
                        ),
                    }
                    CAPTURE._verified_workflow_identity(valid_identity)

        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(
                CAPTURE.CaptureProblem, "workflow_identity_incomplete"
            ):
                CAPTURE._verified_workflow_identity(identity)

    def write_canonical_run(
        self,
        *,
        failed_suite: str | None = None,
        blocking_gate: str | None = None,
        interrupted_gate: str | None = None,
        all_passed: bool = False,
        source_head: str | None = None,
    ) -> tuple[list[dict], list[str], str | None]:
        configuration = RELEASE._load_config()
        suites = RELEASE.required_simulator_suites(configuration)
        gate_names = RELEASE.canonical_gate_names(configuration, hosted=True)
        target_gate = f"enumerate_{failed_suite}" if failed_suite else None
        terminal_gate = target_gate or blocking_gate or interrupted_gate
        if all_passed:
            terminal_gate = f"enumerate_{suites[-1]['name']}"
        terminal_index = gate_names.index(terminal_gate) if terminal_gate else len(gate_names) - 1
        gates: dict[str, dict[str, object]] = {}
        for index, gate in enumerate(gate_names):
            if index < terminal_index or (all_passed and index <= terminal_index):
                status, exit_code = "passed", 0
            elif gate == interrupted_gate:
                status, exit_code = "running", None
            elif gate == terminal_gate and (failed_suite or blocking_gate):
                status, exit_code = "failed", 65
            else:
                status, exit_code = "not_run", None
            gates[gate] = {"status": status, "exitCode": exit_code, "failureKind": None}
            if index <= terminal_index:
                marker = "in_progress\n" if gate == interrupted_gate else (
                    f"{exit_code}\n" if exit_code is not None else "not_run\n"
                )
                (self.logs / f"{gate}.exit").write_text(marker, encoding="ascii")

        suite_records: dict[str, dict[str, object]] = {}
        for suite in suites:
            identifier = self.write_suite_uuid(suite["name"])
            suite_targets = [suite, *suite.get("additionalTargets", [])]
            suite_records[suite["name"]] = {
                "scheme": suite["scheme"],
                "targets": [
                    {
                        "targetName": target["targetName"],
                        "targetIdentifier": target["targetIdentifier"],
                    }
                    for target in suite_targets
                ],
                "simulator": {"udid": identifier, "name": "iPhone fixture"},
            }
            gate = f"enumerate_{suite['name']}"
            if gate not in gates or gate_names.index(gate) > terminal_index:
                continue
            destination = f"platform=iOS Simulator,id={identifier}"
            log = self.logs / f"{gate}.log"
            lines = [
                f"$ /usr/bin/xcodebuild -scheme {suite['scheme']} -destination {destination} -enumerate-tests -test-enumeration-format json"
            ]
            if suite["name"] == failed_suite:
                bundle = self.make_bundle(f"Test-{suite['name']}-failed.xcresult", b"failed-result")
                lines.append(f"Result bundle written to: {bundle}")
            elif gates[gate]["status"] == "passed":
                bundle = self.make_bundle(f"Test-{suite['name']}-passed.xcresult", b"passed-result")
                lines.append(f"Result bundle written to: {bundle}")
            log.write_text("\n".join(lines) + "\n", encoding="utf-8")

        first_failure = None
        if failed_suite or blocking_gate:
            failed_gate = target_gate or blocking_gate
            first_failure = {"gate": failed_gate, "exitCode": 65, "failureKind": "test_failure"}
        manifest = {
            "schemaVersion": 1,
            "repository": "danielbyon/PikaDex",
            "configuredSimulatorDestination": "platform=iOS Simulator,name=iPhone 17,OS=27.0",
            "gates": gates,
            "suites": suite_records,
            "firstFailure": first_failure,
            "uiSimulatorOwnership": {
                "path": "inventory/ui-simulator-ownership.json",
                "ownerToken": "fixture-owner-token",
                "deviceIdentifier": suite_records.get("UserJourneyUITests", {}).get("simulator", {}).get("udid"),
                "state": "booted",
            },
        }
        provenance = {"source": {"head": source_head or self.workflow_identity()["checkoutHead"]}}
        (self.build_root / "evidence").mkdir(parents=True, exist_ok=True)
        (self.build_root / "evidence" / "manifest.json").write_text(
            json.dumps(manifest), encoding="utf-8"
        )
        (self.build_root / "evidence" / "provenance.json").write_text(
            json.dumps(provenance), encoding="utf-8"
        )
        (self.build_root / "evidence" / "toolchain.json").write_text(
            json.dumps(
                {
                    "simulator": {
                        "identifier": self.write_suite_uuid("Modules"),
                        "name": "iPhone fixture",
                    }
                }
            ),
            encoding="utf-8",
        )
        ownership_path = self.build_root / "evidence" / "inventory" / "ui-simulator-ownership.json"
        ownership_path.parent.mkdir(parents=True, exist_ok=True)
        ownership_path.write_text(
            json.dumps(
                {
                    "schemaVersion": 2,
                    "ownerToken": "fixture-owner-token",
                    "verificationRoot": str(self.build_root),
                    "deviceIdentifier": self.write_suite_uuid("UserJourneyUITests"),
                    "device": {
                        "identifier": self.write_suite_uuid("UserJourneyUITests")
                    },
                    "workflowIdentity": {
                        "runId": self.workflow_identity()["runID"],
                        "runAttempt": self.workflow_identity()["attempt"],
                        "workflowSha": self.workflow_identity()["workflowSHA"],
                        "workflowRef": self.workflow_identity()["workflowRef"],
                    },
                }
            ),
            encoding="utf-8",
        )
        return suites, gate_names, target_gate

    def start_marker_writer(self, *steps: str) -> subprocess.Popen[bytes]:
        marker = self.logs / "enumerate_Modules.exit"
        marker.write_text("not_run\n", encoding="ascii")
        writer = self.root / "write_gate_markers.py"
        writer.write_text(
            textwrap.dedent(
                """
                import sys
                import time
                from pathlib import Path

                marker = Path(sys.argv[1])
                for step in sys.argv[2:]:
                    if step.startswith("sleep:"):
                        time.sleep(float(step.split(":", 1)[1]))
                    else:
                        marker.write_text(step + "\\n", encoding="ascii")
                """
            ),
            encoding="utf-8",
        )
        return subprocess.Popen([sys.executable, str(writer), str(marker), *steps])

    def wait_for_gate_writer(self, writer: subprocess.Popen[bytes]) -> None:
        try:
            self.assertEqual(writer.wait(timeout=5), 0)
        finally:
            if writer.poll() is None:
                writer.terminate()
                writer.wait(timeout=5)

    def test_not_run_in_progress_zero_marker_lifecycle(self) -> None:
        writer = self.start_marker_writer("sleep:0.03", "in_progress", "sleep:0.03", "0")
        try:
            exit_code = CAPTURE._wait_for_modules_gate(
                self.build_root, writer.pid, timeout_seconds=2, poll_seconds=0.005
            )
        finally:
            self.wait_for_gate_writer(writer)

        self.assertEqual(exit_code, 0)

    def test_not_run_and_in_progress_are_distinct_marker_states(self) -> None:
        marker = self.logs / "enumerate_Modules.exit"
        marker.write_text("not_run\n", encoding="ascii")
        self.assertEqual(CAPTURE._read_gate_exit(self.build_root), ("not_run", None))

        marker.write_text("in_progress\n", encoding="ascii")
        self.assertEqual(
            CAPTURE._read_gate_exit(self.build_root), ("in_progress", None)
        )

    def test_not_run_in_progress_two_marker_lifecycle(self) -> None:
        writer = self.start_marker_writer("sleep:0.03", "in_progress", "sleep:0.03", "2")
        try:
            exit_code = CAPTURE._wait_for_modules_gate(
                self.build_root, writer.pid, timeout_seconds=2, poll_seconds=0.005
            )
        finally:
            self.wait_for_gate_writer(writer)

        self.assertEqual(exit_code, 2)

    def test_verifier_exit_with_not_run_marker_is_not_reached(self) -> None:
        marker = self.logs / "enumerate_Modules.exit"
        marker.write_text("not_run\n", encoding="ascii")
        verifier = subprocess.Popen([sys.executable, "-c", "pass"])
        verifier.wait(timeout=5)

        with patch.object(CAPTURE, "_process_is_running", return_value=False):
            outcome = CAPTURE.observe_enumeration_result(
                self.build_root, verifier.pid, timeout_seconds=1
            )

        self.assertIn("reason=enumerate_Modules_gate_not_reached", outcome)

    def test_empty_or_partial_marker_reads_retry_until_terminal_status(self) -> None:
        marker = self.logs / "enumerate_Modules.exit"
        for transient in (b"", b"0"):
            with self.subTest(transient=transient):
                marker.write_bytes(transient)

                def finish_marker() -> None:
                    time.sleep(0.04)
                    marker.write_bytes(b"0\n")

                writer = threading.Thread(target=finish_marker)
                writer.start()
                try:
                    state, exit_code = CAPTURE._read_gate_exit(self.build_root)
                finally:
                    writer.join(timeout=2)

                self.assertEqual(state, "completed")
                self.assertEqual(exit_code, 0)

    def test_persistent_malformed_marker_is_an_inspection_error(self) -> None:
        marker = self.logs / "enumerate_Modules.exit"
        marker.write_text("corrupt\n", encoding="ascii")
        started = time.monotonic()

        with patch.object(CAPTURE, "_process_is_running", return_value=True):
            outcome = CAPTURE.observe_enumeration_result(
                self.build_root, os.getpid(), timeout_seconds=1
            )

        self.assertGreaterEqual(time.monotonic() - started, 0.45)
        self.assertIn(
            "enumeration_xcresult_capture=inspection_failed "
            "reason=enumeration_gate_marker_invalid",
            outcome,
        )
        staged_record = (
            self.build_root
            / "diagnostic-staging"
            / "enumeration-capture"
            / "capture-record.json"
        ).read_text(encoding="utf-8")
        self.assertIn("reason=enumeration_gate_marker_invalid", staged_record)
        published = CAPTURE.publish_staged_capture(self.build_root)
        self.assertIn("reason=enumeration_gate_marker_invalid", published)
        status = (self.diagnostics / "collection-status.txt").read_text(
            encoding="utf-8"
        )
        self.assertIn("reason=enumeration_gate_marker_invalid", status)

    def test_direct_capture_reports_persistent_malformed_marker_without_publishing(
        self,
    ) -> None:
        modules = self.make_bundle(
            "Test-Modules-corrupt-marker.xcresult", b"modules-result"
        )
        self.report_result(modules)
        (self.logs / "enumerate_Modules.exit").write_text(
            "corrupt\n", encoding="ascii"
        )

        outcome = CAPTURE.capture_enumeration_xcresult(self.build_root)

        expected = (
            "enumeration_xcresult_capture=inspection_failed "
            "reason=enumeration_gate_marker_invalid"
        )
        status = (self.diagnostics / "collection-status.txt").read_text(
            encoding="utf-8"
        )
        retained = (
            self.diagnostics
            / "enumeration"
            / "enumerate_Modules.xcresult"
        )
        self.assertEqual(outcome, expected)
        self.assertIn(expected, status)
        self.assertNotIn("enumeration_xcresult_capture=captured", status)
        self.assertFalse(retained.exists())

    def test_exact_logged_modules_path_wins_over_unexpected_summary_titles(self) -> None:
        modules = self.make_bundle("Test-Modules-fixture.xcresult", b"modules-result")
        other = self.make_bundle("Test-PokedexTests-fixture.xcresult", b"other-result")
        self.report_result(modules)

        with patch.object(CAPTURE, "_summary_title", return_value=("Unexpected title", True)):
            outcome = CAPTURE.capture_enumeration_xcresult(self.build_root)

        retained = (
            self.diagnostics / "enumeration" / "enumerate_Modules.xcresult" / "payload.bin"
        )
        status = (self.diagnostics / "collection-status.txt").read_text(encoding="utf-8")
        self.assertTrue(outcome.startswith("enumeration_xcresult_capture=captured"), outcome)
        self.assertEqual(retained.read_bytes(), b"modules-result")
        self.assertIn("summary_title=Unexpected%20title", status)
        self.assertIn("name=Test-PokedexTests-fixture.xcresult", status)
        self.assertIn("summary_query_failure=not_queried_exact_log_path_only", status)
        self.assertEqual((other / "payload.bin").read_bytes(), b"other-result")

    def test_failed_enumeration_result_is_captured_and_gate_status_is_preserved(self) -> None:
        modules = self.make_bundle("Test-Modules-failed.xcresult", b"partial-result")
        self.report_result(modules, exit_code=65)

        with patch.object(CAPTURE, "_summary_title", return_value=(None, False)):
            outcome = CAPTURE.capture_enumeration_xcresult(self.build_root)

        retained = (
            self.diagnostics / "enumeration" / "enumerate_Modules.xcresult" / "payload.bin"
        )
        status = (self.diagnostics / "collection-status.txt").read_text(encoding="utf-8")
        self.assertTrue(outcome.startswith("enumeration_xcresult_capture=captured"), outcome)
        self.assertEqual(retained.read_bytes(), b"partial-result")
        self.assertIn("gate_exit_code=65", outcome)
        self.assertEqual((self.logs / "enumerate_Modules.exit").read_text(), "65\n")
        self.assertIn("gate_exit_code=65", status)

    def test_incomplete_enumeration_records_missing_result_without_selecting_other_bundle(self) -> None:
        other = self.make_bundle("Test-PokedexTests-fixture.xcresult", b"not-modules")
        (self.logs / "enumerate_Modules.log").write_text(
            "xcodebuild enumeration failed before writing a result\n", encoding="utf-8"
        )
        (self.logs / "enumerate_Modules.exit").write_text("2\n", encoding="utf-8")

        outcome = CAPTURE.capture_enumeration_xcresult(self.build_root)

        self.assertIn("reason=modules_result_path_not_reported", outcome)
        self.assertFalse(
            (self.diagnostics / "enumeration" / "enumerate_Modules.xcresult").exists()
        )
        self.assertEqual((other / "payload.bin").read_bytes(), b"not-modules")
        status = (self.diagnostics / "collection-status.txt").read_text(encoding="utf-8")
        self.assertIn("name=Test-PokedexTests-fixture.xcresult", status)
        self.assertIn("capture=not_attempted", status)

    def test_reported_path_outside_verified_test_logs_is_rejected(self) -> None:
        outside = self.root / "Test-Modules-outside.xcresult"
        outside.mkdir()
        (outside / "payload.bin").write_bytes(b"outside")
        candidate = self.make_bundle("Test-PokedexTests-fixture.xcresult", b"not-modules")
        self.report_result(outside)

        outcome = CAPTURE.capture_enumeration_xcresult(self.build_root)

        self.assertIn("reason=reported_path_outside_test_logs", outcome)
        self.assertFalse(
            (self.diagnostics / "enumeration" / "enumerate_Modules.xcresult").exists()
        )
        self.assertEqual((candidate / "payload.bin").read_bytes(), b"not-modules")

    def test_observer_stages_result_before_it_disappears_from_derived_data(self) -> None:
        bundle_path = self.test_logs / "Test-Modules-transient.xcresult"
        producer = self.root / "produce_transient_result.py"
        producer.write_text(
            textwrap.dedent(
                """
                import os
                import time
                from pathlib import Path

                root = Path(os.environ["BUILD_ROOT"])
                bundle = root / "work/DerivedData/Logs/Test/Test-Modules-transient.xcresult"
                bundle.mkdir()
                (bundle / "Info.plist").write_text("fixture bundle\\n")
                (bundle / "payload.bin").write_bytes(b"transient-modules-result")
                log = root / "evidence/logs/enumerate_Modules.log"
                log.write_text("Test session results, code coverage, and logs:\\n\\t" + str(bundle) + "\\n")
                (root / "evidence/logs/enumerate_Modules.exit").write_text("0\\n")
                staged = root / "diagnostic-staging/enumeration-capture/enumerate_Modules.xcresult"
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline and not staged.is_dir():
                    time.sleep(0.01)
                if not staged.is_dir():
                    raise SystemExit("observer did not stage the result promptly")
                import shutil
                shutil.rmtree(bundle)
                """
            ),
            encoding="utf-8",
        )
        environment = os.environ.copy()
        environment["BUILD_ROOT"] = str(self.build_root)
        producer_process = subprocess.Popen([sys.executable, str(producer)], env=environment)
        try:
            with patch.object(CAPTURE, "_summary_title", return_value=(None, False)):
                outcome = CAPTURE.observe_enumeration_result(
                    self.build_root, producer_process.pid, timeout_seconds=10, poll_seconds=0.01
                )
            self.assertEqual(producer_process.wait(timeout=10), 0)
        finally:
            if producer_process.poll() is None:
                producer_process.terminate()
                producer_process.wait(timeout=5)

        staged = (
            self.build_root
            / "diagnostic-staging"
            / "enumeration-capture"
            / "enumerate_Modules.xcresult"
            / "payload.bin"
        )
        self.assertTrue(outcome.startswith("enumeration_xcresult_capture=staged"), outcome)
        self.assertFalse(bundle_path.exists())
        self.assertEqual(staged.read_bytes(), b"transient-modules-result")

    def test_reported_symlink_is_rejected_without_reading_outside_bundle(self) -> None:
        outside = self.root / "outside.xcresult"
        outside.mkdir()
        sentinel = outside / "secret.txt"
        sentinel.write_text("outside sentinel\n", encoding="utf-8")
        link = self.test_logs / "Test-Modules-symlink.xcresult"
        link.symlink_to(outside, target_is_directory=True)
        self.report_result(link)

        with patch.object(CAPTURE, "_summary_title", return_value=(None, False)):
            outcome = CAPTURE.capture_enumeration_xcresult(self.build_root)

        self.assertIn("reason=reported_bundle_symlink", outcome)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "outside sentinel\n")
        self.assertFalse((self.diagnostics / "enumeration").exists())
        status = (self.diagnostics / "collection-status.txt").read_text(encoding="utf-8")
        self.assertIn("capture=rejected_symlink", status)

    def test_bundle_replaced_by_symlink_after_discovery_is_rejected(self) -> None:
        bundle = self.make_bundle("Test-Modules-replaced.xcresult", b"original")
        outside = self.root / "outside.xcresult"
        outside.mkdir()
        (outside / "secret.txt").write_text("outside sentinel\n", encoding="utf-8")
        self.report_result(bundle)
        open_child = CAPTURE._open_child_directory
        replaced = False

        def replace_before_open(parent_fd: int, name: str, **kwargs: object) -> int:
            nonlocal replaced
            if name == bundle.name and kwargs.get("expected_identity") is not None and not replaced:
                shutil.rmtree(bundle)
                bundle.symlink_to(outside, target_is_directory=True)
                replaced = True
            return open_child(parent_fd, name, **kwargs)

        with patch.object(CAPTURE, "_open_child_directory", side_effect=replace_before_open):
            outcome = CAPTURE.capture_enumeration_xcresult(self.build_root)

        self.assertTrue(replaced)
        self.assertIn("reason=reported_bundle_symlink", outcome)
        self.assertEqual((outside / "secret.txt").read_text(), "outside sentinel\n")

    def test_nested_directory_replacement_is_rejected_without_following_symlink(self) -> None:
        bundle = self.make_bundle("Test-Modules-nested-replacement.xcresult", b"payload")
        nested = bundle / "Data"
        nested.mkdir()
        (nested / "part.bin").write_bytes(b"inside")
        outside = self.root / "outside"
        outside.mkdir()
        secret = outside / "secret.txt"
        secret.write_text("outside sentinel\n", encoding="utf-8")
        self.report_result(bundle)
        inventory = CAPTURE._inventory_bundle_fd
        replaced = False

        def inventory_then_replace(fd: int, *args: object, **kwargs: object) -> tuple[int, int, dict]:
            nonlocal replaced
            result = inventory(fd, *args, **kwargs)
            if not replaced:
                shutil.rmtree(nested)
                nested.symlink_to(outside, target_is_directory=True)
                replaced = True
            return result

        with patch.object(CAPTURE, "_inventory_bundle_fd", side_effect=inventory_then_replace):
            outcome = CAPTURE.capture_enumeration_xcresult(self.build_root)

        self.assertTrue(replaced)
        self.assertIn("reason=bundle_changed_before_copy", outcome)
        self.assertEqual(secret.read_text(encoding="utf-8"), "outside sentinel\n")
        self.assertFalse((self.diagnostics / "enumeration").exists())

    def test_size_and_file_count_limits_are_reported(self) -> None:
        for limit_name, options, expected in (
            ("bytes", {"max_bytes": 8}, "reason=over_size_limit"),
            ("files", {"max_files": 1}, "reason=file_count_limit"),
        ):
            with self.subTest(limit=limit_name):
                modules = self.make_bundle(f"Test-Modules-{limit_name}.xcresult", b"payload")
                if limit_name == "files":
                    (modules / "extra.bin").write_bytes(b"extra")
                self.report_result(modules)

                outcome = CAPTURE.capture_enumeration_xcresult(self.build_root, **options)

                self.assertIn(expected, outcome)
                self.assertFalse(
                    (self.diagnostics / "enumeration" / "enumerate_Modules.xcresult").exists()
                )
                shutil.rmtree(self.build_root / "diagnostic-staging", ignore_errors=True)
                status_file = self.diagnostics / "collection-status.txt"
                if status_file.exists():
                    status_file.unlink()

    def test_copy_timeout_is_reported(self) -> None:
        modules = self.make_bundle("Test-Modules-timeout.xcresult", b"payload")
        self.report_result(modules)
        copy_tree = CAPTURE._copy_tree

        def slow_copy(*args: object, **kwargs: object) -> None:
            time.sleep(5)
            copy_tree(*args, **kwargs)

        with patch.object(CAPTURE, "_copy_tree", side_effect=slow_copy):
            outcome = CAPTURE.capture_enumeration_xcresult(
                self.build_root, copy_timeout_seconds=1
            )

        self.assertIn("enumeration_xcresult_capture=copy_timed_out seconds=1", outcome)
        self.assertFalse(
            (self.diagnostics / "enumeration" / "enumerate_Modules.xcresult").exists()
        )

    def test_existing_artifact_is_preserved_at_the_one_artifact_limit(self) -> None:
        modules = self.make_bundle("Test-Modules-existing-artifact.xcresult", b"new-result")
        self.report_result(modules)
        existing = self.diagnostics / "enumeration" / "enumerate_Modules.xcresult"
        existing.mkdir(parents=True)
        sentinel = existing / "sentinel.txt"
        sentinel.write_text("existing artifact\n", encoding="utf-8")

        outcome = CAPTURE.capture_enumeration_xcresult(self.build_root)

        self.assertIn("reason=artifact_limit_reached", outcome)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "existing artifact\n")

    def test_workflow_wrapper_returns_the_canonical_verifier_status(self) -> None:
        workflow = (REPOSITORY_ROOT / ".github" / "workflows" / "ci.yml").read_text(
            encoding="utf-8"
        )
        step = workflow.split("      - name: Build app and run canonical suites\n", 1)[1]
        run_block = step.split("        run: |\n", 1)[1].split("      # Run this before", 1)[0]
        shell = textwrap.dedent(run_block)
        scripts = self.root / "workflow-fixture" / "Scripts"
        scripts.mkdir(parents=True)
        verifier = scripts / "ci_catalog_verification.py"
        verifier.write_text(
            "import os, sys\n"
            "if sys.argv[1:] != ['app']:\n"
            "    raise SystemExit(2)\n"
            "raise SystemExit(int(os.environ['CANONICAL_STATUS']))\n",
            encoding="utf-8",
        )
        observer = scripts / "capture_enumeration_xcresult.py"
        observer.write_text(
            "import json, os, sys\n"
            "open(os.environ['OBSERVER_ARGS_PATH'], 'w').write(json.dumps(sys.argv[1:]))\n"
            "sys.exit(int(os.environ['OBSERVER_STATUS']))\n",
            encoding="utf-8",
        )
        sampler = scripts / "capture_simulator_lifecycle.py"
        sampler.write_text(
            "import os, sys\n"
            "sys.exit(int(os.environ['SAMPLER_STATUS']))\n",
            encoding="utf-8",
        )
        environment = os.environ.copy()
        environment["PIKADEX_RELEASE_BUILD_ROOT"] = str(self.build_root)
        environment["OBSERVER_ARGS_PATH"] = str(self.root / "observer-args.json")
        environment["PIKADEX_DIAGNOSTIC_DEADLINE_EPOCH"] = str(int(time.time() + 30))
        environment["PIKADEX_SIMULATOR_DESTINATION"] = "platform=iOS Simulator,name=iPhone 17,OS=27.0"
        for canonical_status, observer_status, sampler_status in (
            (0, 0, 0),
            (2, 0, 0),
            (65, 0, 0),
            (0, 7, 0),
            (0, 0, 9),
        ):
            with self.subTest(
                canonical_status=canonical_status,
                observer_status=observer_status,
                sampler_status=sampler_status,
            ):
                environment["CANONICAL_STATUS"] = str(canonical_status)
                environment["OBSERVER_STATUS"] = str(observer_status)
                environment["SAMPLER_STATUS"] = str(sampler_status)
                result = subprocess.run(
                    ["bash", "-c", shell],
                    cwd=scripts.parent,
                    env=environment,
                    text=True,
                    capture_output=True,
                    timeout=10,
                )
                self.assertEqual(result.returncode, canonical_status, result.stderr)
                if observer_status:
                    self.assertIn("Enumeration result observer failed", result.stdout)
                if sampler_status:
                    self.assertIn("Lifecycle sampler failed", result.stdout)
        observer_arguments = json.loads(
            Path(environment["OBSERVER_ARGS_PATH"]).read_text(encoding="utf-8")
        )
        self.assertIn("--watch-canonical-suites", observer_arguments)
        self.assertNotIn("--watch-suites", observer_arguments)

    def test_missing_modules_gate_does_not_hide_a_later_suite_failure(self) -> None:
        pokedex = self.make_bundle(
            "Test-PokedexTests-missing-modules-gate.xcresult", b"failed-tests"
        )
        (self.logs / "enumerate_PokedexTests.log").write_text(
            f"Result bundle written to: {pokedex}\n", encoding="utf-8"
        )
        (self.logs / "enumerate_PokedexTests.exit").write_text(
            "65\n", encoding="ascii"
        )

        with patch.object(
            CAPTURE, "_wait_for_suite_gate", side_effect=[None, 65]
        ) as wait_for_gate:
            outcome = CAPTURE.observe_enumeration_result(
                self.build_root,
                os.getpid(),
                suites=("Modules", "PokedexTests"),
                failure_only=True,
                timeout_seconds=2,
            )

        self.assertEqual(wait_for_gate.call_count, 2)
        self.assertIn("suite=PokedexTests", outcome)
        self.assertIn("enumeration_xcresult_capture=staged", outcome)
        published = CAPTURE.publish_staged_capture(self.build_root)
        self.assertIn("suite=PokedexTests", published)
        self.assertIn("captured_identity_missing", published)
        self.assertFalse((self.diagnostics / "enumeration").exists())

    def test_failure_only_observer_advances_from_modules_to_failed_suite(self) -> None:
        modules = self.make_bundle("Test-Modules-passed.xcresult", b"modules-result")
        pokedex = self.make_bundle("Test-PokedexTests-failed.xcresult", b"partial-tests")
        for suite, bundle, exit_code in (
            ("Modules", modules, 0),
            ("PokedexTests", pokedex, 65),
        ):
            (self.logs / f"enumerate_{suite}.log").write_text(
                "Test session results, code coverage, and logs:\n"
                f"\t{bundle}\n",
                encoding="utf-8",
            )
            (self.logs / f"enumerate_{suite}.exit").write_text(
                f"{exit_code}\n", encoding="ascii"
            )

        deadline_epoch = time.time() + 60
        with (
            patch.object(CAPTURE, "_wait_for_suite_gate", side_effect=[0, 65]),
            patch.object(
                CAPTURE, "_capture_to_staging", wraps=CAPTURE._capture_to_staging
            ) as capture,
        ):
            outcome = CAPTURE.observe_enumeration_result(
                self.build_root,
                os.getpid(),
                suites=("Modules", "PokedexTests"),
                failure_only=True,
                timeout_seconds=2,
                deadline_epoch=deadline_epoch,
            )

        capture.assert_called_once()
        self.assertEqual(capture.call_args.kwargs["deadline_epoch"], deadline_epoch)

        staged = (
            self.build_root
            / "diagnostic-staging"
            / "enumeration-capture"
            / "enumerate_PokedexTests.xcresult"
            / "payload.bin"
        )
        self.assertEqual(staged.read_bytes(), b"partial-tests")
        self.assertFalse(
            (
                self.build_root
                / "diagnostic-staging"
                / "enumeration-capture"
                / "enumerate_Modules.xcresult"
            ).exists()
        )
        self.assertIn("suite=PokedexTests", outcome)

        published = CAPTURE.publish_staged_capture(self.build_root)
        self.assertIn("suite=PokedexTests", published)
        self.assertIn("captured_identity_missing", published)
        self.assertFalse((self.diagnostics / "enumeration").exists())

    def test_failure_only_observer_records_success_without_retaining_a_bundle(self) -> None:
        modules = self.make_bundle("Test-Modules-passed.xcresult", b"modules-result")
        pokedex = self.make_bundle("Test-PokedexTests-passed.xcresult", b"tests-result")
        for suite, bundle in (("Modules", modules), ("PokedexTests", pokedex)):
            (self.logs / f"enumerate_{suite}.log").write_text(
                f"Result bundle written to: {bundle}\n", encoding="utf-8"
            )
            (self.logs / f"enumerate_{suite}.exit").write_text("0\n", encoding="ascii")

        with patch.object(CAPTURE, "_wait_for_suite_gate", side_effect=[0, 0]):
            outcome = CAPTURE.observe_enumeration_result(
                self.build_root,
                os.getpid(),
                suites=("Modules", "PokedexTests"),
                failure_only=True,
                timeout_seconds=2,
            )

        self.assertTrue(outcome.startswith("enumeration_xcresult_capture=skipped"))
        self.assertIn("suite=PokedexTests", outcome)
        published = CAPTURE.publish_staged_capture(self.build_root)
        self.assertTrue(published.startswith("enumeration_xcresult_capture=skipped"))
        self.assertFalse((self.diagnostics / "enumeration").exists())

    def test_suite_specific_capture_keeps_existing_bundle_limits(self) -> None:
        pokedex = self.make_bundle("Test-PokedexTests-large.xcresult", b"too-large")
        (self.logs / "enumerate_PokedexTests.log").write_text(
            f"Result bundle written to: {pokedex}\n", encoding="utf-8"
        )
        (self.logs / "enumerate_PokedexTests.exit").write_text("65\n", encoding="ascii")

        outcome = CAPTURE.capture_enumeration_xcresult(
            self.build_root, suite="PokedexTests", max_bytes=4
        )

        self.assertIn("reason=over_size_limit", outcome)
        self.assertIn("suite=PokedexTests", outcome)
        self.assertFalse(
            (self.diagnostics / "enumeration" / "enumerate_PokedexTests.xcresult").exists()
        )

    def test_expired_diagnostic_deadline_stops_before_gate_or_bundle_capture(self) -> None:
        with patch.object(CAPTURE, "_wait_for_suite_gate") as wait_for_gate:
            outcome = CAPTURE.observe_enumeration_result(
                self.build_root,
                os.getpid(),
                suites=("Modules", "PokedexTests"),
                failure_only=True,
                timeout_seconds=10,
                deadline_epoch=time.time() - 1,
            )

        wait_for_gate.assert_not_called()
        self.assertIn("reason=diagnostic_deadline_reached", outcome)
        with patch.object(CAPTURE, "_scan_candidates", return_value=([], False)) as scan:
            capture_record = CAPTURE._capture_to_staging(
                self.build_root,
                deadline_epoch=time.time() - 1,
            )
        scan.assert_not_called()
        self.assertIn(
            "reason=diagnostic_deadline_reached", capture_record["reason"]
        )
        published = CAPTURE.publish_staged_capture(self.build_root)
        self.assertIn("reason=diagnostic_deadline_reached", published)
        self.assertFalse((self.diagnostics / "enumeration").exists())

    def test_bundle_copy_timeout_is_clamped_to_remaining_diagnostic_time(self) -> None:
        modules = self.make_bundle("Test-Modules-deadline.xcresult", b"result")
        self.report_result(modules, exit_code=65)
        observed_timeouts: list[float] = []

        def fail_copy(*args: object, **kwargs: object) -> None:
            observed_timeouts.append(float(args[5]))
            raise CAPTURE.CaptureProblem("copy_failed reason=test_copy_stop")

        with patch.object(CAPTURE, "_copy_bundle_fd", side_effect=fail_copy):
            record = CAPTURE._capture_to_staging(
                self.build_root,
                copy_timeout_seconds=45,
                gate_exit_code=65,
                deadline_epoch=time.time() + 1,
            )

        self.assertEqual(record["state"], "failed")
        self.assertEqual(len(observed_timeouts), 1)
        self.assertGreater(observed_timeouts[0], 0)
        self.assertLessEqual(observed_timeouts[0], 1)

    def test_bundle_inventory_timeout_is_clamped_to_copy_budget(self) -> None:
        bundle = self.make_bundle("Test-Modules-inventory-budget.xcresult", b"result")
        _stage_path, stage_fd = CAPTURE._ensure_capture_staging(self.build_root)
        source_fd = os.open(bundle, CAPTURE._directory_flags())
        try:
            with patch.object(
                CAPTURE,
                "_inventory_bundle_fd",
                wraps=CAPTURE._inventory_bundle_fd,
            ) as inventory:
                CAPTURE._copy_bundle_fd(
                    source_fd,
                    stage_fd,
                    f"inventory-budget-{os.getpid()}",
                    max_files=100,
                    max_bytes=1024,
                    copy_timeout_seconds=1,
                )
        finally:
            os.close(source_fd)
            os.close(stage_fd)

        self.assertEqual(inventory.call_count, 1)
        self.assertLessEqual(inventory.call_args.kwargs["timeout_seconds"], 1)

    def test_capture_stops_after_candidate_scan_when_deadline_expires(self) -> None:
        with (
            patch.object(
                CAPTURE,
                "_scan_candidates",
                side_effect=lambda _fd: signal.raise_signal(signal.SIGALRM),
            ) as scan,
            patch.object(CAPTURE, "_reported_result_name") as reported_result,
        ):
            record = CAPTURE._capture_to_staging(
                self.build_root,
                deadline_epoch=time.time() + 60,
            )

        scan.assert_called_once()
        reported_result.assert_not_called()
        self.assertIn("reason=diagnostic_deadline_reached", record["reason"])

    def test_deadline_result_survives_timer_cleanup_failure(self) -> None:
        with patch.object(
            CAPTURE.signal,
            "setitimer",
            side_effect=[None, OSError("timer cleanup failed")],
        ):
            with self.assertRaisesRegex(
                CAPTURE.CaptureProblem, "reason=diagnostic_deadline_reached"
            ):
                with CAPTURE._diagnostic_deadline_timer(time.time() + 60):
                    signal.raise_signal(signal.SIGALRM)

    def test_workflow_publishes_the_enumeration_capture_once_within_finalization(self) -> None:
        workflow = (REPOSITORY_ROOT / ".github" / "workflows" / "ci.yml").read_text(
            encoding="utf-8"
        )

        publish_invocations = [
            line
            for line in workflow.splitlines()
            if "Scripts/capture_enumeration_xcresult.py" in line
            and "--publish-staged" in line
        ]
        self.assertEqual(len(publish_invocations), 1)
        self.assertIn("--require-identity", publish_invocations[0])
        self.assertIn("capture enumeration-result-publish 6 65536", workflow)

    def test_job_clock_precedes_checkout_and_anchors_both_deadlines(self) -> None:
        workflow = (REPOSITORY_ROOT / ".github" / "workflows" / "ci.yml").read_text(
            encoding="utf-8"
        )
        clock_marker = "      - name: Record job start and diagnostic deadline\n"
        checkout_marker = "      - name: Check out source\n"
        self.assertLess(workflow.index(clock_marker), workflow.index(checkout_marker))
        step = workflow.split(clock_marker, 1)[1].split("      - name:", 1)[0]
        run_block = textwrap.dedent(step.split("        run: |\n", 1)[1])
        with tempfile.TemporaryDirectory() as temporary_directory:
            output_path = Path(temporary_directory) / "github-output"
            environment = os.environ.copy()
            environment["GITHUB_OUTPUT"] = str(output_path)
            result = subprocess.run(
                ["bash", "-c", run_block],
                env=environment,
                text=True,
                capture_output=True,
                timeout=5,
            )
            output_text = output_path.read_text(encoding="utf-8")

        self.assertEqual(result.returncode, 0, result.stderr)
        output = dict(
            line.split("=", 1)
            for line in output_text.splitlines()
        )
        self.assertEqual(
            int(output["diagnostic_deadline_epoch"])
            - int(output["job_started_epoch"]),
            80 * 60,
        )
        self.assertEqual(
            int(output["job_deadline_epoch"]) - int(output["job_started_epoch"]),
            90 * 60,
        )

    def test_identity_step_uses_environment_inputs_and_rejects_mismatched_head(self) -> None:
        workflow = (REPOSITORY_ROOT / ".github" / "workflows" / "ci.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("fetch-depth: 0", workflow)
        marker = "      - name: Verify workflow experiment identity\n"
        step = workflow.split(marker, 1)[1].split("      - name:", 1)[0]
        run_block = textwrap.dedent(step.split("        run: |\n", 1)[1])
        env_block = step.split("        env:\n", 1)[1].split("        shell:", 1)[0]
        self.assertNotIn("${{", run_block)
        for input_name in (
            "expected_candidate_head",
            "expected_candidate_tree",
            "expected_workflow_blob",
        ):
            self.assertIn(input_name, env_block)

        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            executable = root / "git"
            executable.write_text(
                "#!/bin/sh\n"
                "case \"$*\" in\n"
                "  'rev-parse HEAD') printf '%s\\n' actual-head ;;\n"
                "  'rev-parse HEAD^{tree}') printf '%s\\n' actual-tree ;;\n"
                "  'rev-parse actual-head:.github/workflows/ci.yml') printf '%s\\n' actual-blob ;;\n"
                "  *) exit 2 ;;\n"
                "esac\n",
                encoding="utf-8",
            )
            executable.chmod(0o700)
            output_path = root / "github-output"
            environment = os.environ.copy()
            environment.update(
                {
                    "PATH": f"{root}:{environment['PATH']}",
                    "GITHUB_EVENT_NAME": "workflow_dispatch",
                    "GITHUB_SHA": "actual-head",
                    "GITHUB_WORKFLOW_SHA": "actual-head",
                    "GITHUB_OUTPUT": str(output_path),
                    "PIKADEX_EXPECTED_CANDIDATE_HEAD": "different-head",
                    "PIKADEX_EXPECTED_CANDIDATE_TREE": "actual-tree",
                    "PIKADEX_EXPECTED_WORKFLOW_BLOB": "actual-blob",
                }
            )
            result = subprocess.run(
                ["bash", "-c", run_block],
                env=environment,
                text=True,
                capture_output=True,
                timeout=5,
            )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("identity", result.stdout.lower() + result.stderr.lower())

    def test_identity_failure_gates_canonical_stages_and_branch_push_is_main_only(self) -> None:
        workflow = (REPOSITORY_ROOT / ".github" / "workflows" / "ci.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("steps.workflow_identity.outcome == 'success'", workflow)
        push_section = workflow.split("  push:\n", 1)[1].split("  workflow_dispatch:", 1)[0]
        self.assertIn("      - main", push_section)
        self.assertEqual(workflow.count("name: PikaDex CI"), 1)
        self.assertIn("timeout-minutes: 90", workflow)

    def test_canonical_plan_covers_required_simulator_suites_and_intervening_gates(self) -> None:
        configuration = RELEASE._load_config()
        suites = RELEASE.required_simulator_suites(configuration)
        gates = RELEASE.canonical_gate_names(configuration)
        runner = RELEASE.VerificationRunner.__new__(RELEASE.VerificationRunner)
        runner.configuration = configuration

        self.assertEqual(
            [suite["name"] for suite in suites],
            ["Modules", "PokedexTests", "PokedexConcurrencyTests", "UserJourneyUITests"],
        )
        planned = [name for name, _ in runner._plan()]
        self.assertEqual(gates[: len(planned)], planned)
        self.assertEqual(
            gates[len(planned) :],
            [
                "disposable_simulator_cleanup",
                "source_database_integrity",
                "evidence_completeness",
            ],
        )
        self.assertLess(gates.index("execute_DatabasePipelineTests"), gates.index("enumerate_UserJourneyUITests"))
        self.assertLess(gates.index("disposable_simulator_provision"), gates.index("enumerate_UserJourneyUITests"))
        self.assertIn("enumerate_DatabasePipelineTests", gates)
        self.assertNotIn("DatabasePipelineTests", [suite["name"] for suite in suites])

        hosted_gates = RELEASE.canonical_gate_names(configuration, hosted=True)
        hosted_runner = CI.CICatalogVerificationRunner.__new__(CI.CICatalogVerificationRunner)
        hosted_runner.configuration = configuration
        hosted_declared_gates = hosted_runner._planned_gate_names()
        self.assertCountEqual(hosted_gates, hosted_declared_gates)
        self.assertEqual(
            hosted_gates[:11],
            [
                "preflight",
                "toolchain_capture",
                "catalog_fingerprint",
                "crawler_provision",
                "package_provision",
                "network_isolation_probe",
                "catalog_verify",
                "candidate_database_binding",
                "stage_handoff_write",
                "stage_handoff_validation",
                "pokedex_build",
            ],
        )
        for gate_order in (hosted_gates, hosted_declared_gates):
            self.assertLess(
                gate_order.index("execute_DatabasePipelineTests"),
                gate_order.index("disposable_simulator_provision"),
            )
            self.assertLess(
                gate_order.index("disposable_simulator_provision"),
                gate_order.index("enumerate_UserJourneyUITests"),
            )

    def test_canonical_observer_attributes_hosted_prerequisite_failures(self) -> None:
        for gate in (
            "catalog_fingerprint",
            "stage_handoff_write",
            "stage_handoff_validation",
        ):
            with self.subTest(blocking_gate=gate):
                self._reset_fixture()
                self.write_canonical_run(blocking_gate=gate)
                outcome = CAPTURE.observe_canonical_enumeration_result(
                    self.build_root,
                    os.getpid(),
                    workflow_identity=self.workflow_identity(),
                    timeout_seconds=2,
                    poll_seconds=0.001,
                )

                record = json.loads(
                    (
                        self.build_root
                        / "diagnostic-staging"
                        / "enumeration-capture"
                        / "capture-record.json"
                    ).read_text(encoding="utf-8")
                )
                self.assertIn("reason=canonical_gate_blocked", outcome)
                self.assertEqual(record["blocking_gate"], gate)
                self.assertEqual(record["gate_exit_code"], 65)
                self.assertEqual(record["suite"], "Modules")
                self.assertEqual(record["suite_disposition"], "not_reached")
                self.assertFalse(
                    list(
                        (
                            self.build_root
                            / "diagnostic-staging"
                            / "enumeration-capture"
                        ).glob("*.xcresult")
                    )
                )

    def test_canonical_observer_captures_first_failed_simulator_suite(self) -> None:
        suites = RELEASE.required_simulator_suites(RELEASE._load_config())
        identity = self.workflow_identity()
        for index, suite in enumerate(suites, 1):
            with self.subTest(suite=suite["name"]):
                if index > 1:
                    self._reset_fixture()
                self.write_canonical_run(failed_suite=suite["name"])
                outcome = CAPTURE.observe_canonical_enumeration_result(
                    self.build_root,
                    os.getpid(),
                    workflow_identity=identity,
                    timeout_seconds=2,
                    poll_seconds=0.001,
                )

                self.assertIn("enumeration_xcresult_capture=staged", outcome)
                if suite["name"] != "Modules":
                    self.assertIn(f"suite={suite['name']}", outcome)
                record_path = self.build_root / "diagnostic-staging" / "enumeration-capture" / "capture-record.json"
                record = json.loads(record_path.read_text(encoding="utf-8"))
                self.assertEqual(record["suite"], suite["name"])
                self.assertEqual(record["gate_exit_code"], 65)
                selected = record["identity"]
                self.assertEqual(selected["scheme"], suite["scheme"])
                self.assertEqual(selected["gate"], f"enumerate_{suite['name']}")
                self.assertEqual(selected["gateExitCode"], 65)
                self.assertEqual(
                    selected["actualDestination"],
                    f"platform=iOS Simulator,id={self.write_suite_uuid(suite['name'])}",
                )
                self.assertEqual(selected["workflowRunID"], identity["runID"])
                self.assertEqual(selected["workflowAttempt"], identity["attempt"])
                self.assertEqual(selected["sourceRevision"], identity["checkoutHead"])
                self.assertEqual(selected["eventRevision"], identity["eventSHA"])
                self.assertEqual(selected["checkoutHead"], identity["checkoutHead"])
                self.assertEqual(selected["checkoutTree"], identity["checkoutTree"])
                self.assertEqual(selected["workflowRevision"], identity["workflowSHA"])
                self.assertEqual(
                    selected["checkoutWorkflowBlob"],
                    identity["checkoutWorkflowBlob"],
                )
                self.assertEqual(
                    selected["workflowRevisionBlob"],
                    identity["workflowRevisionBlob"],
                )
                self.assertEqual(selected["workflowRef"], identity["workflowRef"])
                self.assertEqual(selected["simulatorUUID"], self.write_suite_uuid(suite["name"]))
                configured = [suite, *suite.get("additionalTargets", [])]
                self.assertEqual(
                    selected["targets"],
                    [
                        {"name": target["targetName"], "identifier": target["targetIdentifier"]}
                        for target in configured
                    ],
                )

                published = CAPTURE.publish_staged_capture(
                    self.build_root,
                    workflow_identity=identity,
                    require_identity=True,
                )
                self.assertIn("enumeration_xcresult_capture=captured", published)
                bundle = (
                    self.diagnostics
                    / "enumeration"
                    / f"enumerate_{suite['name']}.xcresult"
                    / "payload.bin"
                )
                self.assertEqual(bundle.read_bytes(), b"failed-result")
                self.assertEqual(
                    len(list((self.diagnostics / "enumeration").glob("*.xcresult"))),
                    1,
                )

    def test_canonical_publication_rejects_missing_or_mismatched_identity(self) -> None:
        mismatch_fields = (
            "checkoutTree",
            "actualDestination",
            "workflowRevisionBlob",
        )
        cases = ("missing_identity", *mismatch_fields)
        for field in cases:
            with self.subTest(field=field):
                self._reset_fixture()
                self.write_canonical_run(failed_suite="Modules")
                outcome = CAPTURE.observe_canonical_enumeration_result(
                    self.build_root,
                    os.getpid(),
                    workflow_identity=self.workflow_identity(),
                    timeout_seconds=2,
                    poll_seconds=0.001,
                )
                self.assertIn("enumeration_xcresult_capture=staged", outcome)

                record_path = (
                    self.build_root
                    / "diagnostic-staging"
                    / "enumeration-capture"
                    / "capture-record.json"
                )
                record = json.loads(record_path.read_text(encoding="utf-8"))
                if field == "missing_identity":
                    record.pop("identity")
                    expected_reason = "captured_identity_missing"
                else:
                    record["identity"][field] = "tampered"
                    expected_reason = "captured_identity"
                record_path.write_text(json.dumps(record), encoding="utf-8")

                published = CAPTURE.publish_staged_capture(
                    self.build_root,
                    workflow_identity=self.workflow_identity(),
                    require_identity=True,
                )

                self.assertIn(expected_reason, published)
                self.assertFalse((self.diagnostics / "enumeration").exists())

    def test_canonical_publication_rejects_boolean_gate_exit_codes(self) -> None:
        identity = self.workflow_identity()
        self.write_canonical_run(failed_suite="Modules")
        outcome = CAPTURE.observe_canonical_enumeration_result(
            self.build_root,
            os.getpid(),
            workflow_identity=identity,
            timeout_seconds=2,
            poll_seconds=0.001,
        )
        self.assertIn("enumeration_xcresult_capture=staged", outcome)

        record_path = (
            self.build_root
            / "diagnostic-staging"
            / "enumeration-capture"
            / "capture-record.json"
        )
        record = json.loads(record_path.read_text(encoding="utf-8"))
        record["gate_exit_code"] = True
        record["identity"]["gateExitCode"] = True
        record_path.write_text(json.dumps(record), encoding="utf-8")

        manifest_path = self.build_root / "evidence" / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["gates"]["enumerate_Modules"]["exitCode"] = 1
        manifest["firstFailure"]["exitCode"] = 1
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        (self.logs / "enumerate_Modules.exit").write_text("1\n", encoding="utf-8")

        published = CAPTURE.publish_staged_capture(
            self.build_root,
            workflow_identity=identity,
            require_identity=True,
        )

        self.assertIn("captured_gate", published)
        self.assertFalse((self.diagnostics / "enumeration").exists())

    def test_canonical_publication_rejects_boolean_first_failure_exit_code(self) -> None:
        identity = self.workflow_identity()
        self.write_canonical_run(failed_suite="Modules")
        outcome = CAPTURE.observe_canonical_enumeration_result(
            self.build_root,
            os.getpid(),
            workflow_identity=identity,
            timeout_seconds=2,
            poll_seconds=0.001,
        )
        self.assertIn("enumeration_xcresult_capture=staged", outcome)

        record_path = (
            self.build_root
            / "diagnostic-staging"
            / "enumeration-capture"
            / "capture-record.json"
        )
        record = json.loads(record_path.read_text(encoding="utf-8"))
        record["gate_exit_code"] = 1
        record["identity"]["gateExitCode"] = 1
        record_path.write_text(json.dumps(record), encoding="utf-8")

        manifest_path = self.build_root / "evidence" / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["gates"]["enumerate_Modules"]["exitCode"] = 1
        manifest["firstFailure"]["exitCode"] = True
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        (self.logs / "enumerate_Modules.exit").write_text("1\n", encoding="utf-8")

        published = CAPTURE.publish_staged_capture(
            self.build_root,
            workflow_identity=identity,
            require_identity=True,
        )

        self.assertIn("captured_manifest", published)
        self.assertFalse((self.diagnostics / "enumeration").exists())

    def test_disposable_simulator_publication_rejects_empty_owner_tokens(self) -> None:
        for token in (None, "", "   "):
            with self.subTest(owner_token=token):
                self._reset_fixture()
                self.write_canonical_run(failed_suite="UserJourneyUITests")
                identity = self.workflow_identity()
                outcome = CAPTURE.observe_canonical_enumeration_result(
                    self.build_root,
                    os.getpid(),
                    workflow_identity=identity,
                    timeout_seconds=2,
                    poll_seconds=0.001,
                )
                self.assertIn("enumeration_xcresult_capture=staged", outcome)

                manifest_path = self.build_root / "evidence" / "manifest.json"
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                manifest_ownership = manifest["uiSimulatorOwnership"]
                ownership_path = (
                    self.build_root
                    / "evidence"
                    / "inventory"
                    / "ui-simulator-ownership.json"
                )
                ownership = json.loads(ownership_path.read_text(encoding="utf-8"))
                if token is None:
                    manifest_ownership.pop("ownerToken", None)
                    ownership.pop("ownerToken", None)
                else:
                    manifest_ownership["ownerToken"] = token
                    ownership["ownerToken"] = token
                manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
                ownership_path.write_text(json.dumps(ownership), encoding="utf-8")

                published = CAPTURE.publish_staged_capture(
                    self.build_root,
                    workflow_identity=identity,
                    require_identity=True,
                )

                self.assertIn("disposable_simulator_identity", published)
                self.assertFalse((self.diagnostics / "enumeration").exists())

    def test_non_modules_staged_capture_rejects_missing_identity_without_override(self) -> None:
        self.write_canonical_run(failed_suite="PokedexTests")
        outcome = CAPTURE.observe_canonical_enumeration_result(
            self.build_root,
            os.getpid(),
            workflow_identity=self.workflow_identity(),
            timeout_seconds=2,
            poll_seconds=0.001,
        )
        self.assertIn("enumeration_xcresult_capture=staged", outcome)

        record_path = (
            self.build_root
            / "diagnostic-staging"
            / "enumeration-capture"
            / "capture-record.json"
        )
        record = json.loads(record_path.read_text(encoding="utf-8"))
        record.pop("identity")
        record_path.write_text(json.dumps(record), encoding="utf-8")

        published = CAPTURE.publish_staged_capture(self.build_root)

        self.assertIn("captured_identity_missing", published)
        self.assertFalse((self.diagnostics / "enumeration").exists())

    def _reset_fixture(self) -> None:
        self.temporary.cleanup()
        self.temporary = tempfile.TemporaryDirectory(prefix="pikadex-enumeration-capture-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.build_root = self.root / "PikaDex-A2"
        self.test_logs = self.build_root / "work" / "DerivedData" / "Logs" / "Test"
        self.logs = self.build_root / "evidence" / "logs"
        self.diagnostics = self.build_root / "evidence" / "hosted-simulator-diagnostics"
        self.test_logs.mkdir(parents=True)
        self.logs.mkdir(parents=True)
        self.diagnostics.mkdir(parents=True)

    def write_suite_uuid(self, suite_name: str) -> str:
        if suite_name == "UserJourneyUITests":
            return "00000000-0000-4000-8000-000000000004"
        return "00000000-0000-4000-8000-000000000001"

    def test_canonical_observer_reports_blocking_gate_without_capturing_a_suite_bundle(self) -> None:
        for gate in (
            "execute_PokedexTests",
            "execute_DatabasePipelineTests",
            "disposable_simulator_provision",
            "catalog_verify",
            "enumerate_UserJourneyUITests",
        ):
            with self.subTest(blocking_gate=gate):
                if gate != "execute_PokedexTests":
                    self._reset_fixture()
                self.write_canonical_run(blocking_gate=gate)
                if gate == "enumerate_UserJourneyUITests":
                    (self.logs / f"{gate}.log").write_text(
                        "$ /usr/bin/xcodebuild -scheme UserJourneyUITests "
                        "-destination platform=iOS Simulator,id="
                        f"{self.write_suite_uuid('UserJourneyUITests')} -build-for-testing\n",
                        encoding="utf-8",
                    )
                outcome = CAPTURE.observe_canonical_enumeration_result(
                    self.build_root,
                    os.getpid(),
                    workflow_identity=self.workflow_identity(),
                    timeout_seconds=2,
                    poll_seconds=0.001,
                )

                self.assertIn("reason=canonical_gate_blocked", outcome)
                record = json.loads(
                    (self.build_root / "diagnostic-staging" / "enumeration-capture" / "capture-record.json").read_text(encoding="utf-8")
                )
                self.assertEqual(record["blocking_gate"], gate)
                self.assertEqual(record["gate_exit_code"], 65)
            if not gate.startswith("enumerate_"):
                self.assertEqual(record["suite_disposition"], "not_reached")
                self.assertIn("suite_disposition=not_reached", outcome)
                self.assertFalse(list((self.build_root / "diagnostic-staging" / "enumeration-capture").glob("*.xcresult")))

    def test_exited_verifier_uses_manifest_first_failure_when_gate_markers_are_missing(self) -> None:
        self.write_canonical_run(blocking_gate="execute_PokedexTests")
        for marker in self.logs.glob("*.exit"):
            marker.unlink()
        verifier = subprocess.Popen([sys.executable, "-c", "pass"])
        verifier.wait(timeout=5)

        outcome = CAPTURE.observe_canonical_enumeration_result(
            self.build_root,
            verifier.pid,
            workflow_identity=self.workflow_identity(),
            timeout_seconds=2,
            poll_seconds=0.001,
        )

        record = json.loads(
            (
                self.build_root
                / "diagnostic-staging"
                / "enumeration-capture"
                / "capture-record.json"
            ).read_text(encoding="utf-8")
        )
        self.assertIn("reason=canonical_gate_blocked", outcome)
        self.assertEqual(record["blocking_gate"], "execute_PokedexTests")
        self.assertEqual(record["gate_exit_code"], 65)
        self.assertEqual(record["suite"], "PokedexConcurrencyTests")
        self.assertEqual(record["suite_disposition"], "not_reached")

    def test_manifest_fallback_rejects_boolean_pass_exit_codes(self) -> None:
        self.write_canonical_run(blocking_gate="execute_PokedexTests")
        manifest_path = self.build_root / "evidence" / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["gates"]["preflight"]["exitCode"] = False
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        gate_plan = ["preflight", "enumerate_Modules", "execute_PokedexTests"]

        for gate in ("preflight", "enumerate_Modules"):
            with self.subTest(gate=gate):
                with self.assertRaisesRegex(
                    CAPTURE.CaptureProblem,
                    "canonical_evidence_mismatch",
                ):
                    CAPTURE._completed_gate_from_manifest(
                        self.build_root,
                        gate,
                        gate_plan,
                    )

    def test_manifest_fallback_rejects_boolean_failed_gate_record_exit_code(self) -> None:
        self.write_canonical_run(blocking_gate="execute_PokedexTests")
        manifest_path = self.build_root / "evidence" / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["gates"]["execute_PokedexTests"]["exitCode"] = True
        manifest["firstFailure"]["exitCode"] = 1
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        gate_plan = ["preflight", "execute_PokedexTests"]

        with self.assertRaisesRegex(
            CAPTURE.CaptureProblem,
            "canonical_evidence_mismatch",
        ):
            CAPTURE._completed_gate_from_manifest(
                self.build_root,
                "preflight",
                gate_plan,
            )

    def test_marker_backed_gate_rejects_boolean_exit_codes(self) -> None:
        for case in ("passed", "failed_gate", "failed_first_failure"):
            with self.subTest(case=case):
                self._reset_fixture()
                self.write_canonical_run(blocking_gate="execute_PokedexTests")
                manifest_path = self.build_root / "evidence" / "manifest.json"
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                gate_record = manifest["gates"]["preflight"]
                if case == "failed_gate":
                    gate_record["status"] = "failed"
                    gate_record["exitCode"] = True
                    manifest["firstFailure"] = {
                        "gate": "preflight",
                        "exitCode": True,
                    }
                    (self.logs / "preflight.exit").write_text("1\n", encoding="utf-8")
                elif case == "failed_first_failure":
                    gate_record["status"] = "failed"
                    gate_record["exitCode"] = 1
                    manifest["firstFailure"] = {
                        "gate": "preflight",
                        "exitCode": True,
                    }
                    (self.logs / "preflight.exit").write_text("1\n", encoding="utf-8")
                else:
                    gate_record["exitCode"] = False
                manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

                with self.assertRaisesRegex(
                    CAPTURE.CaptureProblem,
                    "canonical_evidence_mismatch",
                ):
                    CAPTURE._wait_for_canonical_gate(
                        self.build_root,
                        os.getpid(),
                        "preflight",
                        2,
                        0.001,
                        gate_plan=["preflight"],
                    )

    def test_canonical_observer_distinguishes_interruption_mismatch_and_all_pass(self) -> None:
        self.write_canonical_run(interrupted_gate="enumerate_Modules")
        verifier = subprocess.Popen([sys.executable, "-c", "pass"])
        verifier.wait(timeout=5)
        interrupted = CAPTURE.observe_canonical_enumeration_result(
            self.build_root,
            verifier.pid,
            workflow_identity=self.workflow_identity(),
            timeout_seconds=2,
            poll_seconds=0.001,
        )
        self.assertIn("reason=enumeration_interrupted", interrupted)
        interrupted_record = json.loads(
            (
                self.build_root
                / "diagnostic-staging"
                / "enumeration-capture"
                / "capture-record.json"
            ).read_text(encoding="utf-8")
        )
        self.assertEqual(interrupted_record["blocking_gate"], "enumerate_Modules")
        self.assertEqual(interrupted_record["suite_disposition"], "interrupted")

        self._reset_fixture()
        self.write_canonical_run(interrupted_gate="enumerate_Modules")
        (self.logs / "enumerate_Modules.exit").unlink()
        verifier = subprocess.Popen([sys.executable, "-c", "pass"])
        verifier.wait(timeout=5)
        missing_marker = CAPTURE.observe_canonical_enumeration_result(
            self.build_root,
            verifier.pid,
            workflow_identity=self.workflow_identity(),
            timeout_seconds=2,
            poll_seconds=0.001,
        )
        self.assertIn("reason=canonical_gate_interrupted", missing_marker)
        missing_marker_record = json.loads(
            (
                self.build_root
                / "diagnostic-staging"
                / "enumeration-capture"
                / "capture-record.json"
            ).read_text(encoding="utf-8")
        )
        self.assertEqual(missing_marker_record["blocking_gate"], "enumerate_Modules")
        self.assertEqual(missing_marker_record["suite_disposition"], "interrupted")

        self._reset_fixture()
        self.write_canonical_run(interrupted_gate="enumerate_Modules")
        verifier = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"]
        )
        try:
            deadline_outcome = CAPTURE.observe_canonical_enumeration_result(
                self.build_root,
                verifier.pid,
                workflow_identity=self.workflow_identity(),
                timeout_seconds=5,
                poll_seconds=0.001,
                deadline_epoch=time.time() + 0.05,
            )
        finally:
            if verifier.poll() is None:
                verifier.terminate()
                verifier.wait(timeout=5)
        self.assertIn("reason=diagnostic_deadline_reached", deadline_outcome)

        self._reset_fixture()
        self.write_canonical_run(interrupted_gate="execute_DatabasePipelineTests")
        verifier = subprocess.Popen([sys.executable, "-c", "pass"])
        verifier.wait(timeout=5)
        blocked_gate = CAPTURE.observe_canonical_enumeration_result(
            self.build_root,
            verifier.pid,
            workflow_identity=self.workflow_identity(),
            timeout_seconds=2,
            poll_seconds=0.001,
        )
        self.assertIn("reason=canonical_gate_interrupted", blocked_gate)
        self.assertIn("blocking_gate=execute_DatabasePipelineTests", blocked_gate)
        blocked_record = json.loads(
            (
                self.build_root
                / "diagnostic-staging"
                / "enumeration-capture"
                / "capture-record.json"
            ).read_text(encoding="utf-8")
        )
        self.assertEqual(blocked_record["blocking_gate"], "execute_DatabasePipelineTests")
        self.assertEqual(blocked_record["suite_disposition"], "not_reached")

        self._reset_fixture()
        self.write_canonical_run(failed_suite="Modules")
        manifest_path = self.build_root / "evidence" / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["gates"]["enumerate_Modules"] = {"status": "passed", "exitCode": 0}
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        mismatch = CAPTURE.observe_canonical_enumeration_result(
            self.build_root,
            os.getpid(),
            workflow_identity=self.workflow_identity(),
            timeout_seconds=2,
            poll_seconds=0.001,
        )
        self.assertIn("reason=canonical_evidence_mismatch", mismatch)

        self._reset_fixture()
        self.write_canonical_run(failed_suite="Modules", source_head="4" * 40)
        source_mismatch = CAPTURE.observe_canonical_enumeration_result(
            self.build_root,
            os.getpid(),
            workflow_identity=self.workflow_identity(),
            timeout_seconds=2,
            poll_seconds=0.001,
        )
        self.assertIn("reason=canonical_evidence_mismatch source_revision", source_mismatch)

        self._reset_fixture()
        self.write_canonical_run(failed_suite="UserJourneyUITests")
        owner_path = self.build_root / "evidence" / "inventory" / "ui-simulator-ownership.json"
        owner = json.loads(owner_path.read_text(encoding="utf-8"))
        owner["workflowIdentity"]["runAttempt"] = "1"
        owner_path.write_text(json.dumps(owner), encoding="utf-8")
        owner_mismatch = CAPTURE.observe_canonical_enumeration_result(
            self.build_root,
            os.getpid(),
            workflow_identity=self.workflow_identity(),
            timeout_seconds=2,
            poll_seconds=0.001,
        )
        self.assertIn("reason=canonical_evidence_mismatch disposable_simulator_owner", owner_mismatch)
        self.assertFalse(list((self.build_root / "diagnostic-staging" / "enumeration-capture").glob("*.xcresult")))

        self._reset_fixture()
        self.write_canonical_run(all_passed=True)
        passed = CAPTURE.observe_canonical_enumeration_result(
            self.build_root,
            os.getpid(),
            workflow_identity=self.workflow_identity(),
            timeout_seconds=2,
            poll_seconds=0.001,
        )
        self.assertIn("reason=all_required_simulator_enumerations_passed", passed)

    def test_workflow_uses_configuration_driven_observer_and_exports_verified_identity(self) -> None:
        workflow = (REPOSITORY_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        step = workflow.split("      - name: Build app and run canonical suites\n", 1)[1]
        run_block = step.split("        run: |\n", 1)[1].split("      # Run this before", 1)[0]

        self.assertIn("--watch-canonical-suites", run_block)
        self.assertNotIn("--watch-suites", run_block)
        for value in (
            "PIKADEX_OBSERVED_CHECKOUT_HEAD",
            "PIKADEX_OBSERVED_CHECKOUT_TREE",
            "PIKADEX_OBSERVED_WORKFLOW_SHA",
            "PIKADEX_OBSERVED_WORKFLOW_REVISION_BLOB",
            "GITHUB_WORKFLOW_REF",
            "GITHUB_RUN_ID",
            "GITHUB_RUN_ATTEMPT",
        ):
            self.assertIn(value, workflow)


if __name__ == "__main__":
    unittest.main()
