import datetime as dt
import sys
import json
import tempfile
from pathlib import Path
from unittest.mock import patch
import unittest

from Scripts import capture_simulator_failure as capture


class SimulatorFailureCaptureTests(unittest.TestCase):
    def test_late_failure_query_uses_gate_end_not_job_start(self):
        end = dt.datetime(2026, 12, 8, 20, 37, 55, tzinfo=dt.timezone.utc)
        start = end - dt.timedelta(seconds=286)
        terminal, context = capture.failure_windows(start, end, end + dt.timedelta(minutes=3))
        self.assertEqual(terminal, (end - dt.timedelta(seconds=45), end + dt.timedelta(seconds=15)))
        self.assertEqual(context, (end - dt.timedelta(seconds=210), terminal[0]))

    def test_flooded_queries_keep_independent_tails(self):
        command = [sys.executable, "-c"]
        first, status = capture.capture_tail(command + ["print('line\\n' * 100 + 'terminal')"], 2, 40)
        self.assertTrue(status["truncated"])
        self.assertTrue(first.endswith(b"terminal\n"))
        second, status = capture.capture_tail(command + ["print('line\\n' * 100 + 'context')"], 2, 40)
        self.assertTrue(status["truncated"])
        self.assertTrue(second.endswith(b"context\n"))
        self.assertTrue(first.endswith(b"terminal\n"))

    def test_oversized_final_record_keeps_raw_suffix(self):
        output, status = capture.capture_tail(
            [sys.executable, "-c", "print('x' * 106 + 'end')"], 2, 64
        )
        self.assertTrue(status["truncated"])
        self.assertEqual(len(output), 64)
        self.assertTrue(output.endswith(b"end\n"))

    def test_completed_capture_also_signals_its_owned_process_group(self):
        original = capture.os.killpg
        events = []
        def signal_group(pid, signum):
            events.append("signal")
            original(pid, signum)
        original_wait = capture.subprocess.Popen.wait
        def wait(process, *args, **kwargs):
            events.append("wait")
            return original_wait(process, *args, **kwargs)
        with (patch.object(capture.os, "killpg", side_effect=signal_group),
              patch.object(capture.subprocess.Popen, "wait", new=wait)):
            _, status = capture.capture_tail([sys.executable, "-c", "print('terminal')"], 2, 128)
        self.assertEqual(status["exitCode"], 0)
        self.assertEqual(events[:2], ["signal", "wait"])

    def test_gate_completion_cannot_follow_canonical_run_completion(self):
        now, manifest = self.failure_fixture()
        manifest["finishedAt"] = "2026-12-08T20:37:50+00:00"
        with self.assertRaisesRegex(ValueError, "contradicts"):
            capture.select_failure(manifest, now)

    def test_timeout_retains_partial_output(self):
        command = [sys.executable, "-c", "import time; print('partial', flush=True); time.sleep(30)"]
        output, status = capture.capture_tail(command, 0.5, 128)
        self.assertIn(b"partial", output)
        self.assertEqual(status["outcome"], "timed_out")

    def test_first_failure_must_agree_with_the_gate(self):
        now, manifest = self.failure_fixture()
        manifest["gates"]["disposable_simulator_provision"]["exitCode"] = 65
        with self.assertRaisesRegex(ValueError, "disagree"):
            capture.select_failure(manifest, now)

    def test_timestamps_reject_stale_future_and_non_utc_values(self):
        now, manifest = self.failure_fixture()
        gate = manifest["gates"]["disposable_simulator_provision"]
        for value in ("garbage", "2026-12-08T20:37:55-08:00", "2026-12-08T20:37:55"):
            with self.subTest(value=value):
                gate["startedAt"] = value
                with self.assertRaisesRegex(ValueError, "invalid gate start"):
                    capture.select_failure(manifest, now)
        _, manifest = self.failure_fixture()
        with self.assertRaisesRegex(ValueError, "stale"):
            capture.select_failure(manifest, now + dt.timedelta(hours=2))
        gate = manifest["gates"]["disposable_simulator_provision"]
        gate["finishedAt"] = (now + dt.timedelta(seconds=1)).isoformat()
        with self.assertRaisesRegex(ValueError, "contradicts"):
            capture.select_failure(manifest, now)

    def test_command_fallback_requires_unique_matching_completion(self):
        now, manifest = self.failure_fixture()
        gate = manifest["gates"]["disposable_simulator_provision"]
        command = ["/usr/bin/xcrun", "simctl", "list", "devices", "--json"]
        manifest["firstFailure"]["message"] = f"TimeoutExpired: Command {command!r} timed out"
        gate["simulatorCommands"] = [{
            "command": command, "startedAt": gate["startedAt"],
            "finishedAt": gate.pop("finishedAt"), "outcome": "timed_out", "timeoutSeconds": 180,
        }]
        self.assertEqual(capture.select_failure(manifest, now)[-1], "command_completion")
        gate["simulatorCommands"] *= 2
        with self.assertRaisesRegex(ValueError, "No unique"):
            capture.select_failure(manifest, now)

    def test_historical_query_requires_finalization(self):
        now, manifest = self.failure_fixture()
        self.assertIsNotNone(capture.select_failure(manifest, now))
        manifest["runState"] = "failed"
        with self.assertRaisesRegex(ValueError, "Invalid canonical run completion"):
            capture.select_failure(manifest, now, require_finalized=True)
        manifest["finishedAt"] = now.isoformat()
        manifest["runState"] = "in_progress"
        with self.assertRaisesRegex(ValueError, "terminal failed run"):
            capture.select_failure(manifest, now, require_finalized=True)

    def test_redacted_command_fallback_checks_the_recorded_run_token(self):
        now, manifest = self.failure_fixture()
        gate = manifest["gates"]["disposable_simulator_provision"]
        token = "00000000-0000-0000-0000-000000000031"
        device = "00000000-0000-0000-0000-000000000032"
        manifest["uiSimulatorOwnership"] = {"ownerToken": token, "deviceIdentifier": device}
        command = ["/usr/bin/xcrun", "simctl", "spawn", device, "launchctl", "setenv",
                   "PIKADEX_TEST_PROFILE_TOKEN", "<redacted>"]
        gate["simulatorCommands"] = [{
            "command": command, "startedAt": gate["startedAt"],
            "finishedAt": gate.pop("finishedAt"), "outcome": "timed_out", "timeoutSeconds": 180,
        }]
        manifest["firstFailure"]["message"] = f"TimeoutExpired: Command {[*command[:-1], token]!r} timed out"
        self.assertEqual(capture.select_failure(manifest, now)[-1], "command_completion")
        manifest["firstFailure"]["message"] = f"TimeoutExpired: Command {[*command[:-1], device]!r} timed out"
        with self.assertRaisesRegex(ValueError, "No unique"):
            capture.select_failure(manifest, now)

    def test_snapshot_must_fall_between_gate_completion_and_cleanup(self):
        end, _ = self.failure_fixture()
        report = {"firstFailure": {"gate": "disposable_simulator_provision"},
                  "workflow": {"runId": "12"}, "checkout": {"head": "a" * 40},
                  "cleanup": {"startedAt": (end + dt.timedelta(seconds=4)).isoformat()}}
        snapshot = {key: report[key] for key in ("firstFailure", "workflow", "checkout")}
        snapshot.update(finishedAt=end.isoformat(), processCapture={"outcome": "completed"})
        for seconds, expected in ((-1, "unavailable"), (2, snapshot["processCapture"]), (5, "unavailable")):
            snapshot["observedAt"] = (end + dt.timedelta(seconds=seconds)).isoformat()
            self.assertEqual(capture.matching_snapshot(snapshot, report, end), expected)

    def test_nonzero_collection_reports_partial_output_separately(self):
        output, status = capture.capture_tail(
            [sys.executable, "-c", "print('service unavailable'); raise SystemExit(7)"], 2, 128
        )
        self.assertEqual(output, b"service unavailable\n")
        self.assertEqual(status["outcome"], "command_failed")
        self.assertEqual(status["exitCode"], 7)
        self.assertTrue(status["partial"])

    def test_collect_binds_failure_to_run_checkout_and_owned_simulator(self):
        now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
        head, tree = "a" * 40, "b" * 40
        workflow = {"runId": "12", "runAttempt": "3", "workflowSha": "c" * 40,
                    "workflowRef": "repo/.github/workflows/ci.yml@refs/heads/main"}
        environment = {"GITHUB_RUN_ID": "12", "GITHUB_RUN_ATTEMPT": "3",
                       "GITHUB_WORKFLOW_SHA": "c" * 40, "GITHUB_WORKFLOW_REF": workflow["workflowRef"]}
        device = {"identifier": "a13ab2c6-ac6b-4b4a-88f5-6223f699d093", "name": "Disposable",
                  "runtime": "iOS-27-0", "deviceTypeIdentifier": "iPhone-17"}
        gate = "disposable_simulator_provision"
        disposition = {"failureKind": "infrastructure_unavailable", "exitCode": 2}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".pokedex-release-verification").write_bytes(capture.ROOT_MARKER)
            evidence = root / "evidence"
            diagnostics = evidence / capture.DIAGNOSTICS
            diagnostics.mkdir(parents=True)
            (evidence / "inventory").mkdir()
            (diagnostics / "collection-status.txt").write_text(
                f"workflow_run_id=12\nworkflow_run_attempt=3\nworkflow_file_sha={workflow['workflowSha']}\n"
                f"workflow_ref={workflow['workflowRef']}\ncheckout_commit={head}\ncheckout_tree={tree}\n"
            )
            ownership = {"workflowIdentity": workflow, "verificationRoot": folder, "schemaVersion": 2,
                         "state": "deleted", "ownerToken": "token", "device": device,
                         "deviceIdentifier": device["identifier"]}
            (evidence / "inventory/ui-simulator-ownership.json").write_text(json.dumps(ownership))
            (evidence / "stage-handoff.json").write_text(json.dumps(
                {"workflow": workflow, "repository": {"head": head, "tree": tree}}
            ))
            manifest = {
                "startedAt": (now - dt.timedelta(minutes=80)).isoformat(), "runState": "failed",
                "finishedAt": now.isoformat(),
                "firstFailure": {"gate": gate, **disposition}, "workflowIdentity": workflow,
                "uiSimulatorOwnership": {"path": "inventory/ui-simulator-ownership.json", "state": "deleted",
                                         "ownerToken": "token", "deviceIdentifier": device["identifier"]},
                "gates": {
                    gate: {"status": "failed", "startedAt": (now - dt.timedelta(minutes=5)).isoformat(),
                           "finishedAt": (now - dt.timedelta(minutes=1)).isoformat(), **disposition,
                           "simulatorObservation": {"kind": "disposable", "ownershipState": "created",
                                                    "device": device}},
                    "disposable_simulator_cleanup": {"status": "passed", "exitCode": 0},
                },
            }
            manifest_file = evidence / "manifest.json"
            manifest_file.write_text(json.dumps(manifest))
            outcome = {"outcome": "completed", "truncated": False, "partial": False}
            with (patch.dict(capture.os.environ, environment),
                  patch.object(capture, "capture_tail", return_value=(b"retained\n", outcome)) as run,
                  patch.object(capture, "_crash_reports", return_value={"outcome": "completed"})):
                capture.collect("collect", root, head, tree)
            report = json.loads((diagnostics / "failure-capture.json").read_text())
            self.assertEqual(report["firstFailure"], manifest["firstFailure"])
            self.assertEqual(report["cleanup"]["status"], "passed")
            self.assertEqual(report["simulator"]["ownershipState"], "created")
            self.assertEqual(report["simulator"]["finalOwnershipState"], "deleted")
            self.assertEqual(report["simulator"]["device"], device)
            self.assertEqual(list(report["queries"]), ["terminal", "context"])
            self.assertEqual(run.call_count, 2)
            self.assertEqual(json.loads(manifest_file.read_text()), manifest)

            # Modules failures must never borrow a journey simulator's identity.
            manifest["firstFailure"]["gate"] = "execute_Modules"
            with self.assertRaises(ValueError):
                capture._verified_simulator(root, None, manifest, manifest["gates"][gate])
            manifest["modulesSimulatorOwnership"] = dict(manifest["uiSimulatorOwnership"],
                                                         path="inventory/modules-simulator-ownership.json")
            (evidence / "inventory/modules-simulator-ownership.json").write_text(json.dumps(ownership))
            observed = capture._verified_simulator(root, None, manifest, manifest["gates"][gate])
            self.assertEqual(observed["device"], device)
            manifest["firstFailure"]["gate"] = gate
            # A mismatched checkout cannot launch the log query or replace evidence.
            with (patch.dict(capture.os.environ, environment),
                  patch.object(capture, "capture_tail") as run):
                with self.assertRaises(FileExistsError):
                    capture.collect("collect", root, head, "d" * 40)
                run.assert_not_called()
            self.assertEqual(json.loads((diagnostics / "failure-capture.json").read_text()), report)

    @staticmethod
    def failure_fixture():
        now = dt.datetime(2026, 12, 8, 20, 40, tzinfo=dt.timezone.utc)
        gate = "disposable_simulator_provision"
        disposition = {"failureKind": "infrastructure_unavailable", "exitCode": 2}
        return now, {
            "startedAt": "2026-12-08T19:27:35+00:00",
            "firstFailure": {"gate": gate, **disposition},
            "gates": {gate: {"status": "failed", "startedAt": "2026-12-08T20:33:09+00:00",
                             "finishedAt": "2026-12-08T20:37:55+00:00", **disposition}},
        }
