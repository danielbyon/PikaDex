"""Exercise result selection, bounded copying, and failure handling with fixtures."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import textwrap
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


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

    def test_run_bound_completion_releases_missing_and_incomplete_marker_waits(self) -> None:
        binding = {"run_id": "42", "run_attempt": "2", "job_id": "99", "head_sha": "a" * 40}
        record = self.root / "verifier-completion.json"
        record.write_text(json.dumps({**binding, "verifier_pid": 1234, "verifier_status": 7}))
        self.assertIsNone(CAPTURE._wait_for_modules_gate(
            self.build_root, 1234, 1, completion_record=record, completion_binding=binding
        ))

        marker = self.logs / "enumerate_Modules.exit"
        marker.write_text("in_progress\n", encoding="ascii")
        with self.assertRaisesRegex(CAPTURE.CaptureProblem, "gate_incomplete"):
            CAPTURE._wait_for_modules_gate(
                self.build_root, 1234, 1, completion_record=record, completion_binding=binding
            )

    def test_run_bound_completion_rejects_mismatched_binding(self) -> None:
        record = self.root / "verifier-completion.json"
        record.write_text(json.dumps({"run_id": "old", "verifier_pid": 1234, "verifier_status": 1}))
        with self.assertRaisesRegex(CAPTURE.CaptureProblem, "completion_record_mismatch"):
            CAPTURE._wait_for_modules_gate(
                self.build_root, 1234, 1,
                completion_record=record,
                completion_binding={"run_id": "new"},
            )

    def test_run_bound_completion_rejects_null_and_boolean_status(self) -> None:
        binding = {"run_id": "42", "run_attempt": "2"}
        record = self.root / "verifier-completion.json"
        for payload in (
            "null",
            json.dumps({**binding, "verifier_pid": 1234, "verifier_status": True}),
        ):
            with self.subTest(payload=payload):
                record.write_text(payload, encoding="utf-8")
                with self.assertRaisesRegex(CAPTURE.CaptureProblem, "completion_record_invalid"):
                    CAPTURE._wait_for_modules_gate(
                        self.build_root, 1234, 1,
                        completion_record=record,
                        completion_binding=binding,
                    )

    def test_completion_record_final_gate_reread_uses_remaining_wait(self) -> None:
        binding = {"run_id": "42"}
        record = self.root / "verifier-completion.json"
        record.write_text(json.dumps({
            **binding, "verifier_pid": 1234, "verifier_status": 7,
        }), encoding="utf-8")
        clock = SimpleNamespace(monotonic=Mock(side_effect=[10.0, 10.05, 10.1, 10.9]))
        with patch.object(CAPTURE, "_read_gate_exit", side_effect=[
            ("not_run", None), ("completed", 7),
        ]) as read_gate, patch.object(CAPTURE, "time", clock):
            self.assertEqual(CAPTURE._wait_for_modules_gate(
                self.build_root, 1234, 1,
                completion_record=record,
                completion_binding=binding,
            ), 7)
        self.assertLessEqual(read_gate.call_args_list[1].kwargs["retry_seconds"], 0.1)

    def test_completion_record_options_must_be_paired(self) -> None:
        with self.assertRaisesRegex(CAPTURE.CaptureProblem, "observer_arguments_invalid"):
            CAPTURE._wait_for_modules_gate(
                self.build_root, 1234, 1,
                completion_record=self.root / "verifier-completion.json",
            )

    def test_cli_rejects_non_object_completion_binding_before_polling(self) -> None:
        with patch.object(CAPTURE.sys, "argv", [
            str(HELPER_PATH), str(self.build_root), "--watch-verifier-pid", "1234",
            "--completion-record", str(self.root / "verifier-completion.json"),
            "--completion-binding-json", "[]",
        ]), patch.object(CAPTURE, "append_status", return_value=True), \
                patch.object(CAPTURE, "_wait_for_modules_gate") as wait_for_gate:
            self.assertEqual(CAPTURE.main(), 1)
        wait_for_gate.assert_not_called()

    def test_summary_process_stays_in_observer_process_group(self) -> None:
        process = Mock()
        process.stdout = Mock()
        process.stdout.fileno.return_value = 7
        process.wait.return_value = 0
        with patch.object(CAPTURE.subprocess, "Popen", return_value=process) as popen, \
                patch.object(CAPTURE.select, "select", return_value=([process.stdout], [], [])), \
                patch.object(CAPTURE.os, "read", side_effect=[b'{"title":"summary"}', b""]):
            self.assertEqual(CAPTURE._summary_title(self.root / "result.xcresult"), ("summary", True))
        self.assertNotIn("start_new_session", popen.call_args.kwargs)

    def test_summary_process_cleanup_signals_only_its_child(self) -> None:
        process = Mock()
        process.poll.return_value = None
        with patch.object(CAPTURE.os, "killpg") as kill_group:
            CAPTURE._stop_summary_process(process)
        process.kill.assert_called_once_with()
        kill_group.assert_not_called()

    def test_completed_gate_marker_takes_precedence_over_mismatched_completion(self) -> None:
        (self.logs / "enumerate_Modules.exit").write_text("0\n", encoding="ascii")
        record = self.root / "verifier-completion.json"
        record.write_text("malformed")
        self.assertEqual(CAPTURE._wait_for_modules_gate(
            self.build_root, 1234, 1,
            completion_record=record,
            completion_binding={"run_id": "current"},
        ), 0)

    def test_pid_disappearance_rereads_terminal_gate_before_missing_classification(self) -> None:
        marker = self.logs / "enumerate_Modules.exit"
        marker.write_text("not_run\n", encoding="ascii")
        with patch.object(CAPTURE, "_process_is_running", return_value=False), \
                patch.object(CAPTURE, "_read_gate_exit", side_effect=[("not_run", None), ("completed", 7)]):
            self.assertEqual(CAPTURE._wait_for_modules_gate(
                self.build_root, 4567, 1, poll_seconds=0.001
            ), 7)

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
        from Scripts import workload_deadline

        workflow = (REPOSITORY_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        step = workflow.split("      - name: Build app and run canonical suites\n", 1)[1]
        self.assertIn("run: python3 Scripts/workload_deadline.py --supervise-app", step)
        identity = {"run_id": "42", "run_attempt": "1", "head_sha": "a" * 40,
                    "job_id": "99", "started_at": "2026-12-18T00:00:00Z"}
        job = {"id": 99, "name": "macos", "run_id": 42, "run_attempt": 1,
               "head_sha": "a" * 40, "started_at": identity["started_at"]}
        context = {"schemaVersion": 1, "repository": "danielbyon/PikaDex", "runId": "42",
                   "runAttempt": "1", "jobId": "99", "jobName": "macos",
                   "jobHeadSha": "a" * 40, "eventSha": "a" * 40,
                   "workflowSha": "b" * 40, "workflowName": "CI",
                   "startedAt": identity["started_at"]}
        env = {"GITHUB_RUN_ID": "42", "GITHUB_RUN_ATTEMPT": "1", "GITHUB_SHA": "a" * 40,
               "GITHUB_REPOSITORY": "danielbyon/PikaDex", "GITHUB_WORKFLOW_SHA": "b" * 40,
               "GITHUB_WORKFLOW": "CI", "GITHUB_EVENT_NAME": "push",
               "PIKADEX_JOB_ID": "99", "PIKADEX_JOB_HEAD_SHA": "a" * 40,
               "PIKADEX_JOB_STARTED_AT": identity["started_at"],
               "PIKADEX_JOB_CONTEXT_JSON": json.dumps(context),
               "PIKADEX_APP_STEP_DEADLINE_MONOTONIC": str(
                   time.monotonic() + workload_deadline.WORKLOAD_SECONDS - workload_deadline.GUARD_SECONDS
               ),
               "PIKADEX_RELEASE_BUILD_ROOT": str(self.build_root), "RUNNER_TEMP": str(self.root)}
        with patch.dict(os.environ, env, clear=True):
            os.environ.pop("PIKADEX_JOB_CONTEXT_JSON")
            with self.assertRaisesRegex(ValueError, "job context is missing"):
                workload_deadline.job_context_from_environment()
        for canonical_status, observer_status, expected in ((0, 0, 0), (2, 0, 2), (65, 0, 65), (0, 7, 0)):
            with self.subTest(canonical_status=canonical_status, observer_status=observer_status), \
                    patch.dict(os.environ, env, clear=False), \
                    patch.object(workload_deadline, "fetch_jobs", return_value=[job]), \
                    patch.object(
                        workload_deadline,
                        "monotonic_workload_deadline",
                        side_effect=lambda *_: time.monotonic() + workload_deadline.WORKLOAD_SECONDS,
                    ), \
                    patch.object(workload_deadline, "supervise_processes", return_value={
                        "verifier_status": canonical_status, "observer_status": observer_status,
                        "deadline_reached": False, "verifier_timed_out": False,
                        "interrupted": False, "verifier_residual_group": False,
                        "observer_residual_group": False, "forced_shutdown": False,
                    }):
                    self.assertEqual(workload_deadline.run_app_supervisor(), expected)


if __name__ == "__main__":
    unittest.main()
