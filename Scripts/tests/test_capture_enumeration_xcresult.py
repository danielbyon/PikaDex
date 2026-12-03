"""Exercise result selection, bounded copying, and failure handling with fixtures."""

from __future__ import annotations

import importlib.util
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


class EnumerationResultSelectionTests(unittest.TestCase):
    def setUp(self) -> None:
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
            "import os, sys\n"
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
        self.assertIn("enumeration_xcresult_capture=captured", published)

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
        retained = (
            self.diagnostics
            / "enumeration"
            / "enumerate_PokedexTests.xcresult"
            / "payload.bin"
        )
        self.assertIn("suite=PokedexTests", published)
        self.assertEqual(retained.read_bytes(), b"partial-tests")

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


if __name__ == "__main__":
    unittest.main()
