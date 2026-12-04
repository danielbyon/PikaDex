"""Regression tests for bounded simulator lifecycle evidence collection."""

from __future__ import annotations

import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

from Scripts import release_verification as RELEASE


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
HELPER_PATH = REPOSITORY_ROOT / "Scripts" / "capture_simulator_lifecycle.py"
SPEC = importlib.util.spec_from_file_location("capture_simulator_lifecycle", HELPER_PATH)
SAMPLER = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
sys.modules[SPEC.name] = SAMPLER
SPEC.loader.exec_module(SAMPLER)


class ProcessSelectionTests(unittest.TestCase):
    def test_prioritizes_test_and_simulator_processes_within_the_process_limit(self) -> None:
        rows = ["PID PPID STAT ELAPSED %CPU %MEM STARTED COMM COMMAND"]
        rows.extend(
            f"{pid} 1 S 00:01 0.0 0.1 Mon Dec 1 12:00:00 2026 Pokedex Pokedex worker-{pid}"
            for pid in range(1000, 1130)
        )
        rows.extend(
            (
                "900 1 S 00:02 0.2 0.1 Mon Dec 1 12:00:00 2026 xctest /Xcode/Runner.xctest",
                "901 1 S 00:03 0.1 0.1 Mon Dec 1 12:00:00 2026 testmanagerd testmanagerd",
                "902 1 S 00:04 0.0 0.1 Mon Dec 1 12:00:00 2026 CoreSimulator CoreSimulatorService",
                "903 1 S 00:05 0.0 0.1 Mon Dec 1 12:00:00 2026 launchd_sim launchd_sim",
            )
        )

        result = SAMPLER.prioritize_processes("\n".join(rows), maximum=128)

        self.assertEqual(len(result["processes"]), 128)
        self.assertEqual(result["matchedCount"], 134)
        self.assertTrue(result["truncated"])
        selected_ids = [item["processID"] for item in result["processes"]]
        self.assertEqual(selected_ids[:4], [900, 901, 902, 903])
        self.assertIn("elapsed", result["processes"][0])
        self.assertEqual(
            result["processes"][0]["processStartTime"], "Mon Dec 1 12:00:00 2026"
        )
        self.assertIn("parentProcessID", result["processes"][0])

    def test_process_start_time_marks_a_reused_pid_as_a_new_process(self) -> None:
        header = "PID PPID STAT ELAPSED %CPU %MEM STARTED COMM COMMAND\n"
        earlier = (
            "900 1 S 00:01 0.2 0.1 Mon Dec 1 12:00:00 2026 "
            "xctest /Xcode/Runner.xctest\n"
        )
        later = (
            "900 1 S 00:01 0.2 0.1 Mon Dec 1 12:01:00 2026 "
            "xctest /Xcode/Runner.xctest\n"
        )
        outputs = iter((header + earlier, header + later))
        writer_stream = io.BytesIO()
        writer = SAMPLER.BoundedWriter(writer_stream, 4096)
        active_processes: dict[int, dict[str, object]] = {}

        with patch.object(
            SAMPLER,
            "_run_bounded_command",
            side_effect=lambda *args, **kwargs: (next(outputs).encode(), "complete"),
        ):
            sample = SAMPLER._sample_processes(
                SAMPLER.PROCESS_COMMAND,
                writer,
                active_processes,
                maximum_processes=128,
                process_sample_count=0,
                last_heartbeat=0,
                deadline_epoch=time.time() + 10,
            )
            SAMPLER._sample_processes(
                SAMPLER.PROCESS_COMMAND,
                writer,
                active_processes,
                maximum_processes=128,
                process_sample_count=sample[0],
                last_heartbeat=sample[1],
                deadline_epoch=time.time() + 10,
            )

        events = [
            json.loads(line)
            for line in writer_stream.getvalue().decode().splitlines()
        ]
        changes = [event for event in events if event["event"] == "process_changed"]
        self.assertEqual(len(changes), 1)
        self.assertEqual(
            changes[0]["processStartTime"], "Mon Dec 1 12:01:00 2026"
        )
        self.assertIn("lstart=", SAMPLER.PROCESS_COMMAND[-1])

    def test_simulator_records_keep_runtime_and_device_identity(self) -> None:
        document = {
            "devices": {
                "com.apple.CoreSimulator.SimRuntime.iOS-27-0": [
                    {
                        "udid": "A1B2-C3D4",
                        "name": "iPhone 17",
                        "state": "Booted",
                        "deviceTypeIdentifier": "com.apple.CoreSimulator.SimDeviceType.iPhone-17",
                    }
                ]
            }
        }

        devices = SAMPLER.parse_simulator_devices(json.dumps(document))

        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0]["deviceID"], "A1B2-C3D4")
        self.assertEqual(devices[0]["runtime"], "com.apple.CoreSimulator.SimRuntime.iOS-27-0")
        self.assertEqual(devices[0]["state"], "Booted")


class BoundedCommandTests(unittest.TestCase):
    def test_command_exceeding_output_limit_is_terminated_before_timeout(self) -> None:
        command = [
            sys.executable,
            "-c",
            "import os, signal; os.write(1, b'x' * 32); "
            "os.write(2, b'y' * 4096); signal.pause()",
        ]

        output, state = SAMPLER._run_bounded_command(
            command,
            timeout_seconds=2,
            maximum_bytes=64,
        )

        self.assertIsNone(output)
        self.assertEqual(state, "output_limit")

    def test_bounded_command_reaps_descendants_that_keep_output_pipes_open(self) -> None:
        child_code = "import time; time.sleep(30)"
        parent_code = (
            "import subprocess, sys; "
            f"subprocess.Popen([sys.executable, '-c', {child_code!r}])"
        )
        command = [sys.executable, "-c", parent_code]
        real_popen = subprocess.Popen
        started_processes: list[subprocess.Popen[bytes]] = []
        started_options: list[dict[str, object]] = []

        def start_process(*args: object, **kwargs: object) -> subprocess.Popen[bytes]:
            process = real_popen(*args, **kwargs)
            started_processes.append(process)
            started_options.append(dict(kwargs))
            return process

        try:
            with patch.object(
                SAMPLER.subprocess, "Popen", side_effect=start_process
            ):
                output, state = SAMPLER._run_bounded_command(
                    command,
                    timeout_seconds=0.5,
                    maximum_bytes=64,
                )

            self.assertIsNone(output)
            self.assertEqual(state, "timed_out")
            self.assertTrue(started_options[0]["start_new_session"])
            self.assertIsNotNone(started_processes[0].poll())
            self.assertFalse(SAMPLER._process_group_exists(started_processes[0].pid))
        finally:
            for process in started_processes:
                try:
                    os.killpg(process.pid, SAMPLER.signal.SIGKILL)
                except ProcessLookupError:
                    pass
                if process.poll() is None:
                    process.wait(timeout=2)


class DeadlineTests(unittest.TestCase):
    def test_log_process_shutdown_waits_are_limited_by_shared_deadline(self) -> None:
        process = MagicMock()
        process.pid = 456
        process.stdout = None
        process.poll.return_value = None
        process.wait.side_effect = subprocess.TimeoutExpired("log-stream", 0.5)

        with (
            patch.object(SAMPLER.os, "killpg") as kill_process_group,
            patch.object(SAMPLER.time, "time", side_effect=[100.0, 100.5]),
        ):
            reaped = SAMPLER._stop_owned_process(
                process, deadline_epoch=100.5
            )

        self.assertFalse(reaped)
        self.assertGreater(process.wait.call_count, 1)
        self.assertLessEqual(
            max(call.kwargs["timeout"] for call in process.wait.call_args_list),
            SAMPLER.PROCESS_GROUP_POLL_INTERVAL_SECONDS,
        )
        kill_process_group.assert_any_call(process.pid, SAMPLER.signal.SIGTERM)
        kill_process_group.assert_any_call(process.pid, SAMPLER.signal.SIGKILL)

    def test_log_process_shutdown_kills_descendants_after_leader_exits(self) -> None:
        process = MagicMock()
        process.pid = 789
        process.stdout = None
        leader_running = True
        group_exists = True

        def leader_poll() -> int | None:
            return None if leader_running else 0

        def leader_wait(*, timeout: float) -> int:
            nonlocal leader_running
            leader_running = False
            return 0

        process.poll.side_effect = leader_poll
        process.wait.side_effect = leader_wait

        def signal_owned_group(process_group_id: int, signal_number: int) -> None:
            nonlocal group_exists
            self.assertEqual(process_group_id, process.pid)
            if signal_number == 0:
                if not group_exists:
                    raise ProcessLookupError
                return
            if signal_number == SAMPLER.signal.SIGKILL:
                group_exists = False

        with patch.object(
            SAMPLER.os, "killpg", side_effect=signal_owned_group
        ) as kill_process_group:
            reaped = SAMPLER._stop_owned_process(
                process, deadline_epoch=time.time() + 5
            )

        self.assertTrue(reaped)
        self.assertEqual(process.wait.call_count, 1)
        signals = [
            call.args[1]
            for call in kill_process_group.call_args_list
            if call.args[1] != 0
        ]
        self.assertEqual(
            signals, [SAMPLER.signal.SIGTERM, SAMPLER.signal.SIGKILL]
        )
        terminate_index = next(
            index
            for index, call in enumerate(kill_process_group.call_args_list)
            if call.args[1] == SAMPLER.signal.SIGTERM
        )
        kill_index = next(
            index
            for index, call in enumerate(kill_process_group.call_args_list)
            if call.args[1] == SAMPLER.signal.SIGKILL
        )
        self.assertGreater(kill_index - terminate_index, 1)

    def test_collection_requires_a_verifier_process_identity(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            build_root = Path(temporary_directory) / "build"
            with patch.object(SAMPLER, "_open_staging_directory") as open_staging:
                with self.assertRaisesRegex(
                    SAMPLER.SamplerProblem, "reason=missing_verifier_pid"
                ):
                    SAMPLER.collect_lifecycle(
                        build_root,
                        deadline_epoch=time.time() + 5,
                        verifier_pid=None,
                        requested_destination="test-destination",
                        run_id="run-id",
                        attempt="1",
                        process_command=None,
                        devices_command=None,
                        log_command=None,
                    )

        open_staging.assert_not_called()

    def test_final_process_sample_skips_when_deadline_cannot_cover_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            build_root = Path(temporary_directory) / "build"
            build_root.mkdir(mode=0o700)
            verifier = subprocess.Popen([sys.executable, "-c", "pass"])
            verifier.wait(timeout=5)

            with patch.object(SAMPLER, "_run_bounded_command") as run_command:
                status = SAMPLER.collect_lifecycle(
                    build_root,
                    deadline_epoch=time.time() + 0.5,
                    verifier_pid=verifier.pid,
                    requested_destination="test-destination",
                    run_id="run-id",
                    attempt="1",
                    process_command=[sys.executable, "-c", "print('unexpected')"],
                    devices_command=None,
                    log_command=None,
                )

        run_command.assert_not_called()
        self.assertEqual(status["stopReason"], "verifier_exited")
        self.assertEqual(status["processSamples"], 0)
        self.assertEqual(status["processCommandState"], "diagnostic_deadline_reached")

    def test_status_reports_when_process_lifecycle_log_is_truncated(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            build_root = Path(temporary_directory) / "build"
            build_root.mkdir(mode=0o700)
            verifier = subprocess.Popen([sys.executable, "-c", "pass"])
            verifier.wait(timeout=5)

            with patch.object(SAMPLER, "MAX_PROCESS_LIFECYCLE_BYTES", 1):
                status = SAMPLER.collect_lifecycle(
                    build_root,
                    deadline_epoch=time.time() + 20,
                    verifier_pid=verifier.pid,
                    requested_destination="test-destination",
                    run_id="run-id",
                    attempt="1",
                    process_command=[
                        sys.executable,
                        "-c",
                        "print('PID PPID STAT ELAPSED %CPU %MEM COMM COMMAND')",
                    ],
                    devices_command=None,
                    log_command=None,
                )

        self.assertEqual(status["stopReason"], "verifier_exited")
        self.assertTrue(status["processLogTruncated"])
        self.assertEqual(status["processLogBytes"], 1)
        self.assertTrue(status["truncationHistory"])

    def test_finalization_budget_is_limited_by_remaining_job_time(self) -> None:
        self.assertEqual(
            SAMPLER.finalization_budget_seconds(10_000, now_epoch=9_988), 12
        )
        self.assertEqual(
            SAMPLER.finalization_budget_seconds(10_000, now_epoch=9_900), 30
        )
        self.assertEqual(
            SAMPLER.finalization_budget_seconds(10_000, now_epoch=10_000), 0
        )

    def test_deadline_stops_diagnostics_without_terminating_the_verifier(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            build_root = Path(temporary_directory) / "build"
            build_root.mkdir(mode=0o700)
            verifier = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(30)"]
            )
            log_code = (
                "import signal,time; "
                "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                "print('live stream ready', flush=True); time.sleep(30)"
            )
            try:
                result = SAMPLER.collect_lifecycle(
                    build_root,
                deadline_epoch=time.time() + 2.5,
                    verifier_pid=verifier.pid,
                    requested_destination="platform=iOS Simulator,name=iPhone 17,OS=27.0",
                    run_id="47023257448",
                    attempt="2",
                    process_command=[sys.executable, "-c", "print('PID PPID STAT ELAPSED %CPU %MEM COMM COMMAND')"],
                    devices_command=None,
                    log_command=[sys.executable, "-c", log_code],
                    sample_interval_seconds=0.04,
                )

                self.assertEqual(result["stopReason"], "deadline")
                self.assertIsNone(verifier.poll())
                self.assertEqual(result["runID"], "47023257448")
                self.assertEqual(result["attempt"], "2")
                status = json.loads(
                    (
                        build_root
                        / "diagnostic-staging"
                        / "simulator-lifecycle"
                        / "sampler-status.json"
                    ).read_text(encoding="utf-8")
                )
                self.assertEqual(status["requestedDestination"], "platform=iOS Simulator,name=iPhone 17,OS=27.0")
                self.assertGreaterEqual(status["processSamples"], 1)
                self.assertIn("liveLogState", status)
            finally:
                if verifier.poll() is None:
                    verifier.terminate()
                    verifier.wait(timeout=5)

    def test_cancellation_reaps_only_the_owned_log_process(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            build_root = Path(temporary_directory) / "build"
            build_root.mkdir(mode=0o700)
            verifier = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(30)"]
            )
            cancellation = threading.Event()
            timer = threading.Timer(0.15, cancellation.set)
            log_code = (
                "import signal,time; "
                "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                "print('live stream ready', flush=True); time.sleep(30)"
            )
            timer.start()
            try:
                result = SAMPLER.collect_lifecycle(
                    build_root,
                    deadline_epoch=time.time() + 5,
                    verifier_pid=verifier.pid,
                    requested_destination="test-destination",
                    run_id="run-id",
                    attempt="1",
                    process_command=[sys.executable, "-c", "print('PID PPID STAT ELAPSED %CPU %MEM COMM COMMAND')"],
                    devices_command=None,
                    log_command=[sys.executable, "-c", log_code],
                    sample_interval_seconds=0.03,
                    stop_event=cancellation,
                )

                self.assertEqual(result["stopReason"], "canceled")
                self.assertIsNone(verifier.poll())
                self.assertEqual(result["liveLogState"], "stopped")
            finally:
                timer.cancel()
                if verifier.poll() is None:
                    verifier.terminate()
                    verifier.wait(timeout=5)


class LogLimitTests(unittest.TestCase):
    def test_live_log_output_is_capped_and_the_stream_process_is_reaped(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            build_root = Path(temporary_directory) / "build"
            build_root.mkdir(mode=0o700)
            verifier = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(30)"]
            )
            log_code = (
                "import sys; "
                "chunk=b'x'*4096; "
                "exec('while True:\\n sys.stdout.buffer.write(chunk)\\n sys.stdout.flush()')"
            )
            try:
                result = SAMPLER.collect_lifecycle(
                    build_root,
                    deadline_epoch=time.time() + 5,
                    verifier_pid=verifier.pid,
                    requested_destination="test-destination",
                    run_id="run-id",
                    attempt="1",
                    process_command=[sys.executable, "-c", "print('PID PPID STAT ELAPSED %CPU %MEM COMM COMMAND')"],
                    devices_command=None,
                    log_command=[sys.executable, "-c", log_code],
                    sample_interval_seconds=0.02,
                    max_log_bytes=1024,
                )

                log_path = (
                    build_root
                    / "diagnostic-staging"
                    / "simulator-lifecycle"
                    / "live-unified-log.log"
                )
                self.assertEqual(log_path.stat().st_size, 1024)
                self.assertEqual(result["liveLogState"], "byte_limit")
                self.assertIsNone(verifier.poll())
            finally:
                if verifier.poll() is None:
                    verifier.terminate()
                    verifier.wait(timeout=5)


class PublicationTests(unittest.TestCase):
    def test_publication_moves_only_owned_regular_files_into_diagnostic_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            build_root = Path(temporary_directory) / "build"
            stage = build_root / "diagnostic-staging" / "simulator-lifecycle"
            destination = build_root / "evidence" / "hosted-simulator-diagnostics"
            build_root.mkdir(mode=0o700)
            (build_root / "diagnostic-staging").mkdir(mode=0o700)
            stage.mkdir(mode=0o700)
            (build_root / "evidence").mkdir(mode=0o755)
            (build_root / "evidence").chmod(0o755)
            destination.mkdir(mode=0o700)
            (destination / "collection-status.txt").write_text(
                "collection_started_at_utc=2026-12-03T00:00:00Z\n",
                encoding="utf-8",
            )
            (stage / "process-lifecycle.jsonl").write_text(
                '{"event":"process_start","processID":42}\n', encoding="utf-8"
            )
            (stage / "simulator-lifecycle.jsonl").write_text(
                '{"event":"simulator_state","deviceID":"ABC"}\n', encoding="utf-8"
            )
            (stage / "live-unified-log.log").write_bytes(b"bounded log\n")
            (stage / "sampler-status.json").write_text(
                json.dumps({"schemaVersion": 1, "state": "complete", "runID": "run-id"}),
                encoding="utf-8",
            )
            for file_path in (*stage.iterdir(), destination / "collection-status.txt"):
                file_path.chmod(0o600)

            result = SAMPLER.publish_lifecycle_capture(
                build_root, finalization_deadline_epoch=time.time() + 10
            )

            self.assertEqual(result["state"], "published")
            published = destination / "simulator-lifecycle"
            self.assertTrue((published / "process-lifecycle.jsonl").is_file())
            self.assertTrue((published / "simulator-lifecycle.jsonl").is_file())
            self.assertTrue((published / "live-unified-log.log").is_file())
            self.assertFalse(stage.exists())

    def test_publication_rejects_a_symlinked_staged_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            build_root = Path(temporary_directory) / "build"
            stage = build_root / "diagnostic-staging" / "simulator-lifecycle"
            destination = build_root / "evidence" / "hosted-simulator-diagnostics"
            build_root.mkdir(mode=0o700)
            (build_root / "diagnostic-staging").mkdir(mode=0o700)
            stage.mkdir(mode=0o700)
            (build_root / "evidence").mkdir(mode=0o700)
            destination.mkdir(mode=0o700)
            external = Path(temporary_directory) / "external.log"
            external.write_text("external evidence\n", encoding="utf-8")
            (stage / "live-unified-log.log").symlink_to(external)

            with self.assertRaises(SAMPLER.SamplerProblem):
                SAMPLER.publish_lifecycle_capture(
                    build_root, finalization_deadline_epoch=time.time() + 10
                )

            self.assertEqual(external.read_text(encoding="utf-8"), "external evidence\n")

    def test_publication_rejects_a_group_writable_evidence_parent(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            build_root = Path(temporary_directory) / "build"
            stage = build_root / "diagnostic-staging" / "simulator-lifecycle"
            evidence = build_root / "evidence"
            destination = evidence / "hosted-simulator-diagnostics"
            build_root.mkdir(mode=0o700)
            (build_root / "diagnostic-staging").mkdir(mode=0o700)
            stage.mkdir(mode=0o700)
            evidence.mkdir(mode=0o700)
            evidence.chmod(0o775)
            destination.mkdir(mode=0o700)

            with self.assertRaisesRegex(
                SAMPLER.SamplerProblem, "reason=evidence_directory_missing"
            ):
                SAMPLER.publish_lifecycle_capture(
                    build_root, finalization_deadline_epoch=time.time() + 10
                )

            self.assertTrue(stage.is_dir())


class WorkflowRegistrationTests(unittest.TestCase):
    def test_sampler_tests_are_registered_in_the_canonical_python_command(self) -> None:
        from Scripts.release_verification import PYTHON_REGRESSION_TEST_MODULES

        self.assertIn(__name__, PYTHON_REGRESSION_TEST_MODULES)
        workflow = (REPOSITORY_ROOT / ".github" / "workflows" / "ci.yml").read_text(
            encoding="utf-8"
        )
        python_step = workflow.split("      - name: Run release verifier Python tests\n", 1)[1]
        self.assertIn(__name__, python_step.split("      - name:", 1)[0])

    def test_workflow_retains_bounded_post_run_unified_log_collection(self) -> None:
        workflow = (REPOSITORY_ROOT / ".github" / "workflows" / "ci.yml").read_text(
            encoding="utf-8"
        )

        sampler_call = workflow.split(
            'python3 Scripts/capture_simulator_lifecycle.py "$PIKADEX_RELEASE_BUILD_ROOT" \\\n',
            1,
        )[1].split("&", 1)[0]
        self.assertIn("--hosted", sampler_call)
        self.assertIn("capture post-run-unified-log 45 8388608", workflow)
        self.assertIn("post-run-unified-log", workflow)
        self.assertIn("finalization_deadline", workflow)
        self.assertIn("--last \"${DIAGNOSTIC_WINDOW_MINUTES}m\"", workflow)
        self.assertIn('timeout_seconds="$remaining_seconds"', workflow)

    def test_diagnostic_bootstrap_uses_private_modes_with_permissive_umask(self) -> None:
        workflow = (REPOSITORY_ROOT / ".github" / "workflows" / "ci.yml").read_text(
            encoding="utf-8"
        )
        step = workflow.split(
            "      - name: Capture hosted simulator diagnostics\n", 1
        )[1]
        run_body = step.split("      run: |\n", 1)[1].split("\n      - name:", 1)[0]
        bootstrap = textwrap.dedent(
            run_body.split("remaining_finalization_seconds() {", 1)[0]
        )

        with tempfile.TemporaryDirectory() as temporary_directory:
            environment = {
                **os.environ,
                "RUNNER_TEMP": temporary_directory,
                "HOME": temporary_directory,
                "DIAGNOSTIC_WINDOW_MINUTES": "60",
                "PIKADEX_JOB_DEADLINE_EPOCH": str(int(time.time()) + 120),
                "GITHUB_RUN_ID": "47023257448",
                "GITHUB_RUN_ATTEMPT": "2",
            }
            result = subprocess.run(
                ["/bin/bash", "-c", f"umask 022\n{bootstrap}"],
                cwd=REPOSITORY_ROOT,
                env=environment,
                text=True,
                capture_output=True,
                timeout=10,
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            diagnostics = (
                Path(temporary_directory)
                / "PikaDex-A2"
                / "evidence"
                / "hosted-simulator-diagnostics"
            )
            status = diagnostics / "collection-status.txt"
            self.assertEqual(diagnostics.stat().st_mode & 0o777, 0o700)
            self.assertEqual(status.stat().st_mode & 0o777, 0o600)


class LifecycleCorrelationTests(unittest.TestCase):
    def test_canonical_evidence_reader_rejects_a_symlinked_parent_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            build_root = Path(temporary_directory) / "build"
            evidence = build_root / "evidence"
            outside = Path(temporary_directory) / "outside"
            build_root.mkdir(mode=0o700)
            evidence.mkdir(mode=0o700)
            outside.mkdir(mode=0o700)
            (outside / "ui-simulator-ownership.json").write_text(
                json.dumps({"ownerToken": "external"}), encoding="utf-8"
            )
            (evidence / "inventory").symlink_to(outside, target_is_directory=True)

            document, error = SAMPLER._read_canonical_json(
                build_root, ("inventory", "ui-simulator-ownership.json")
            )

            self.assertIsNone(document)
            self.assertEqual(error, "not_a_directory")

    def test_workflow_reference_must_match_the_runner_context(self) -> None:
        identity = {
            "eventSHA": "1" * 40,
            "checkoutHead": "1" * 40,
            "checkoutTree": "2" * 40,
            "workflowSHA": "1" * 40,
            "checkoutWorkflowBlob": "3" * 40,
            "workflowRevisionBlob": "3" * 40,
            "workflowRef": "danielbyon/PikaDex/.github/workflows/ci.yml@refs/heads/actual",
        }
        with patch.dict(
            os.environ,
            {
                "GITHUB_REPOSITORY": "danielbyon/PikaDex",
                "GITHUB_REF": "refs/heads/expected",
            },
        ):
            self.assertEqual(SAMPLER._workflow_identity_state(identity), "mismatch")

            valid_at_reference = {
                **identity,
                "workflowRef": "danielbyon/PikaDex/.github/workflows/ci.yml@refs/heads/expected@topic",
            }
            with patch.dict(os.environ, {"GITHUB_REF": "refs/heads/expected@topic"}):
                self.assertEqual(
                    SAMPLER._workflow_identity_state(valid_at_reference), "complete"
                )

    def test_disposable_simulator_identity_requires_a_nonempty_owner_token(self) -> None:
        for owner_token in (None, "", "   "):
            with self.subTest(owner_token=owner_token):
                with tempfile.TemporaryDirectory() as temporary_directory:
                    build_root = Path(temporary_directory) / "build"
                    disposable_id = "00000000-0000-4000-8000-000000000002"
                    workflow_identity = {
                        "workflowSHA": "1" * 40,
                        "workflowRef": "danielbyon/PikaDex/.github/workflows/ci.yml@refs/heads/diagnostic",
                    }
                    ownership = {
                        "schemaVersion": 2,
                        "verificationRoot": str(build_root),
                        "deviceIdentifier": disposable_id,
                        "device": {"identifier": disposable_id},
                        "workflowIdentity": {
                            "runId": "47023257448",
                            "runAttempt": "2",
                            "workflowSha": workflow_identity["workflowSHA"],
                            "workflowRef": workflow_identity["workflowRef"],
                        },
                    }
                    manifest_ownership = {
                        "path": "inventory/ui-simulator-ownership.json",
                        "deviceIdentifier": disposable_id,
                    }
                    if owner_token is not None:
                        ownership["ownerToken"] = owner_token
                        manifest_ownership["ownerToken"] = owner_token
                    manifest = {"uiSimulatorOwnership": manifest_ownership}

                    records, issues = SAMPLER._canonical_suite_identity_records(
                        build_root,
                        [{"name": "UserJourneyUITests", "disposableSimulator": True}],
                        manifest,
                        None,
                        ownership,
                        workflow_identity,
                        "47023257448",
                        "2",
                    )

                self.assertEqual(records, [])
                self.assertIn(
                    {"probe": "disposable_simulator_identity", "state": "mismatch"},
                    issues,
                )

    def test_malformed_disposable_device_record_is_reported_without_raising(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            build_root = Path(temporary_directory) / "build"
            disposable_id = "00000000-0000-4000-8000-000000000002"
            workflow_identity = {
                "workflowSHA": "1" * 40,
                "workflowRef": "danielbyon/PikaDex/.github/workflows/ci.yml@refs/heads/diagnostic",
            }
            ownership = {
                "schemaVersion": 2,
                "ownerToken": "owner-token",
                "verificationRoot": str(build_root),
                "deviceIdentifier": disposable_id,
                "device": None,
                "workflowIdentity": {
                    "runId": "47023257448",
                    "runAttempt": "2",
                    "workflowSha": workflow_identity["workflowSHA"],
                    "workflowRef": workflow_identity["workflowRef"],
                },
            }
            manifest = {
                "uiSimulatorOwnership": {
                    "path": "inventory/ui-simulator-ownership.json",
                    "ownerToken": "owner-token",
                    "deviceIdentifier": disposable_id,
                }
            }

            records, issues = SAMPLER._canonical_suite_identity_records(
                build_root,
                [{"name": "UserJourneyUITests", "disposableSimulator": True}],
                manifest,
                None,
                ownership,
                workflow_identity,
                "47023257448",
                "2",
            )

        self.assertEqual(records, [])
        self.assertIn(
            {"probe": "disposable_simulator_identity", "state": "mismatch"},
            issues,
        )
        self.assertIn(
            {"probe": "simulator_identity_UserJourneyUITests", "state": "missing"},
            issues,
        )

    def test_canonical_gate_transitions_and_simulator_identities_are_recorded(self) -> None:
        workflow_environment = patch.dict(
            os.environ,
            {
                "GITHUB_REPOSITORY": "danielbyon/PikaDex",
                "GITHUB_REF": "refs/heads/diagnostic",
            },
        )
        workflow_environment.start()
        self.addCleanup(workflow_environment.stop)
        with tempfile.TemporaryDirectory() as temporary_directory:
            build_root = Path(temporary_directory) / "build"
            evidence = build_root / "evidence"
            inventory = evidence / "inventory"
            inventory.mkdir(parents=True)
            ordinary_id = "00000000-0000-4000-8000-000000000001"
            disposable_id = "00000000-0000-4000-8000-000000000002"
            manifest_path = evidence / "manifest.json"
            hosted_gate_names = RELEASE.canonical_gate_names(
                RELEASE._load_config(), hosted=True
            )
            manifest = {
                "configuredSimulatorDestination": "platform=iOS Simulator,name=iPhone 17,OS=27.0",
                "gates": {
                    name: {"status": "running", "exitCode": None}
                    for name in hosted_gate_names
                },
                "suites": {},
                "uiSimulatorOwnership": {
                    "path": "inventory/ui-simulator-ownership.json",
                    "ownerToken": "owner-token",
                    "deviceIdentifier": disposable_id,
                    "state": "booted",
                },
            }
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            (evidence / "toolchain.json").write_text(
                json.dumps({"simulator": {"identifier": ordinary_id}}),
                encoding="utf-8",
            )
            (inventory / "ui-simulator-ownership.json").write_text(
                json.dumps(
                    {
                        "schemaVersion": 2,
                        "ownerToken": "owner-token",
                        "verificationRoot": str(build_root),
                        "deviceIdentifier": disposable_id,
                        "device": {"identifier": disposable_id},
                        "workflowIdentity": {
                            "runId": "47023257448",
                            "runAttempt": "2",
                            "workflowSha": "1" * 40,
                            "workflowRef": "danielbyon/PikaDex/.github/workflows/ci.yml@refs/heads/diagnostic",
                        },
                    }
                ),
                encoding="utf-8",
            )
            updated_manifest = dict(manifest)
            updated_manifest["gates"] = {
                name: {"status": "passed", "exitCode": 0}
                for name in hosted_gate_names
            }
            transition = threading.Timer(
                0.05,
                lambda: manifest_path.write_text(
                    json.dumps(updated_manifest), encoding="utf-8"
                ),
            )
            verifier = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(0.2)"]
            )
            transition.start()
            try:
                status = SAMPLER.collect_lifecycle(
                    build_root,
                    deadline_epoch=time.time() + 3,
                    verifier_pid=verifier.pid,
                    requested_destination="platform=iOS Simulator,name=iPhone 17,OS=27.0",
                    run_id="47023257448",
                    attempt="2",
                    hosted=True,
                    workflow_identity={
                        "eventSHA": "1" * 40,
                        "checkoutHead": "1" * 40,
                        "checkoutTree": "2" * 40,
                        "workflowSHA": "1" * 40,
                        "checkoutWorkflowBlob": "3" * 40,
                        "workflowRevisionBlob": "3" * 40,
                        "workflowRef": "danielbyon/PikaDex/.github/workflows/ci.yml@refs/heads/diagnostic",
                    },
                    process_command=[
                        sys.executable,
                        "-c",
                        "print('PID PPID STAT ELAPSED %CPU %MEM STARTED COMM COMMAND')",
                    ],
                    devices_command=[
                        sys.executable,
                        "-c",
                        "import json; print(json.dumps({'devices': {}}))",
                    ],
                    log_command=None,
                    sample_interval_seconds=0.02,
                    simulator_interval_seconds=0.03,
                )
            finally:
                transition.cancel()
                if verifier.poll() is None:
                    verifier.terminate()
                    verifier.wait(timeout=5)

            stage = build_root / "diagnostic-staging" / "simulator-lifecycle"
            process_events = [
                json.loads(line)
                for line in (stage / "process-lifecycle.jsonl").read_text().splitlines()
            ]
            simulator_events = [
                json.loads(line)
                for line in (stage / "simulator-lifecycle.jsonl").read_text().splitlines()
            ]
            gate_events = [event for event in process_events if event.get("event") == "canonical_gate_transition"]
            identity_events = [event for event in simulator_events if event.get("event") == "canonical_simulator_identity"]
            interval_events = [event for event in process_events if event.get("event") == "sampling_interval"]

            self.assertEqual(status["runID"], "47023257448")
            running_gates = [
                event["gate"] for event in gate_events if event["status"] == "running"
            ]
            passed_gates = [
                event["gate"] for event in gate_events if event["status"] == "passed"
            ]
            self.assertEqual(running_gates, hosted_gate_names)
            self.assertEqual(passed_gates, hosted_gate_names)
            for hosted_only_gate in (
                "catalog_fingerprint",
                "stage_handoff_write",
                "stage_handoff_validation",
            ):
                self.assertIn(hosted_only_gate, running_gates)
            identities = {(event["kind"], event["identifier"]) for event in identity_events}
            self.assertIn(("ordinary", ordinary_id), identities)
            self.assertIn(("disposable", disposable_id), identities)
            self.assertTrue(any(event.get("intervalSeconds") is not None for event in interval_events))
            self.assertGreaterEqual(status["processSampling"]["count"], 1)
            self.assertEqual(status["workflowIdentity"]["state"], "complete")
            self.assertGreaterEqual(status["simulatorSampling"]["count"], 1)

    def test_probe_failure_and_truncation_histories_survive_later_success(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            build_root = Path(temporary_directory) / "build"
            (build_root / "evidence").mkdir(parents=True)
            (build_root / "evidence" / "manifest.json").write_text(
                json.dumps({"gates": {}, "suites": {}}), encoding="utf-8"
            )
            verifier = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(30)"]
            )
            cancellation = threading.Event()
            timer = threading.Timer(0.12, cancellation.set)
            timer.start()
            calls = {"process": 0, "simulator": 0}
            process_output = b"PID PPID STAT ELAPSED %CPU %MEM STARTED COMM COMMAND\n"

            def bounded(command: list[str], **_kwargs: object) -> tuple[bytes | None, str]:
                key = "process" if command == ["process"] else "simulator"
                calls[key] += 1
                if calls[key] == 1:
                    return None, "timed_out" if key == "process" else "spawn_failed"
                return (process_output if key == "process" else b'{"devices": {}}'), "complete"

            try:
                with (
                    patch.object(SAMPLER, "_run_bounded_command", side_effect=bounded),
                    patch.object(SAMPLER, "MAX_PROCESS_LIFECYCLE_BYTES", 1),
                    patch.object(SAMPLER, "MAX_SIMULATOR_LIFECYCLE_BYTES", 1),
                ):
                    status = SAMPLER.collect_lifecycle(
                        build_root,
                        deadline_epoch=time.time() + 3,
                        verifier_pid=verifier.pid,
                        requested_destination="test-destination",
                        run_id="run-id",
                        attempt="1",
                        process_command=["process"],
                        devices_command=["simulator"],
                        log_command=None,
                        sample_interval_seconds=0.02,
                        simulator_interval_seconds=0.02,
                        stop_event=cancellation,
                    )
            finally:
                timer.cancel()
                if verifier.poll() is None:
                    verifier.terminate()
                    verifier.wait(timeout=5)

            failures = {(item["probe"], item["state"]) for item in status["probeFailureHistory"]}
            self.assertIn(("process", "timed_out"), failures)
            self.assertIn(("simulator", "spawn_failed"), failures)
            self.assertEqual(status["processCommandState"], "complete")
            self.assertEqual(status["simulatorCommandState"], "complete")
            self.assertTrue(status["truncationHistory"])
            self.assertTrue(status["processSampling"]["intervalsSeconds"])


if __name__ == "__main__":
    unittest.main()
