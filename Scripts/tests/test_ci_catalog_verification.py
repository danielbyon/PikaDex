import contextlib
import hashlib
import io
import json
import os
import signal
import sqlite3
import subprocess
import sys
from pathlib import Path
import tempfile
import textwrap
import unittest
import urllib.error
import urllib.request
from unittest.mock import Mock, patch

from Scripts import ci_catalog_verification as ci_verification
from Scripts import pokemon_reference_verification as reference_verification
from Scripts import release_verification
from Scripts import workload_deadline
from Scripts.tests.fixtures.reference_database import create_reference_database


class CICatalogVerificationStageTests(unittest.TestCase):
    def test_job_head_binding_separates_pr_source_from_merge_sha(self):
        source_sha = "a" * 40
        merge_sha = "b" * 40
        payload = {"pull_request": {"head": {"sha": source_sha}}}
        self.assertEqual(
            workload_deadline.expected_job_head_sha("pull_request", merge_sha, payload),
            source_sha,
        )
        self.assertEqual(
            workload_deadline.expected_job_head_sha("push", merge_sha, None), merge_sha
        )
        for invalid in (None, {}, {"pull_request": {}},
                        {"pull_request": {"head": {"sha": "short"}}}):
            with self.subTest(payload=invalid), self.assertRaises(ValueError):
                workload_deadline.expected_job_head_sha("pull_request", merge_sha, invalid)

    def test_job_head_binding_rejects_conflicting_api_job_sha(self):
        from datetime import datetime, timezone

        expected = "a" * 40
        merge = "b" * 40
        identity = {"run_id": "42", "run_attempt": "1", "head_sha": expected}
        job = {"id": 9, "name": "macos", "run_id": 42, "run_attempt": 1,
               "head_sha": merge, "started_at": "2026-12-18T00:00:00Z"}
        with self.assertRaisesRegex(ValueError, "head_sha"):
            workload_deadline.remaining_minutes(
                [job], identity, datetime(2026, 12, 18, 0, 1, tzinfo=timezone.utc)
            )

    def test_workload_deadline_uses_exact_job_identity_and_conservative_minutes(self):
        from datetime import datetime, timezone

        identity = {"run_id": "42", "run_attempt": "3", "head_sha": "a" * 40}
        jobs = [{"name": "macos", "run_id": 42, "run_attempt": 3,
                 "head_sha": "a" * 40, "started_at": "2026-12-17T00:00:00Z"}]
        now = datetime(2026, 12, 17, 0, 1, 1, tzinfo=timezone.utc)
        self.assertEqual(workload_deadline.remaining_minutes(jobs, identity, now), 147)
        for changed in ({**jobs[0], "head_sha": "b" * 40},
                        {**jobs[0], "run_attempt": 2}):
            with self.assertRaises(ValueError):
                workload_deadline.remaining_minutes([changed], identity, now)
        with self.assertRaises(ValueError):
            workload_deadline.remaining_minutes(jobs * 2, identity, now)

    def test_actual_cleanup_guard_before_at_after_admission_and_test_ceiling(self):
        from datetime import datetime, timedelta, timezone

        identity = {"run_id": "42", "run_attempt": "1", "head_sha": "a" * 40}
        started = datetime(2026, 12, 17, 0, 0, tzinfo=timezone.utc)
        jobs = [{"name": "macos", "run_id": 42, "run_attempt": 1,
                 "head_sha": "a" * 40, "started_at": started.isoformat()}]
        threshold_seconds = (
            workload_deadline.WORKLOAD_SECONDS - workload_deadline.GUARD_SECONDS - 15 * 60
        )
        before = started + timedelta(seconds=threshold_seconds - 1)
        at = started + timedelta(seconds=threshold_seconds)
        after = started + timedelta(seconds=threshold_seconds + 1)
        for instant in (before, at):
            with self.subTest(instant=instant):
                self.assertEqual(
                    workload_deadline.workload_guard_minutes(
                        jobs, identity, instant, minimum_minutes=15, maximum_minutes=14
                    ),
                    14,
                )
        with self.assertRaisesRegex(ValueError, "insufficient workload time"):
            workload_deadline.workload_guard_minutes(
                jobs, identity, after, minimum_minutes=15, maximum_minutes=14
            )
        with self.assertRaises(TimeoutError):
            workload_deadline.workload_guard_minutes(
                jobs,
                identity,
                started + timedelta(seconds=workload_deadline.WORKLOAD_SECONDS),
                minimum_minutes=15,
                maximum_minutes=14,
            )

    def test_workload_deadline_fails_closed_at_expiry_and_clock_skew(self):
        from datetime import datetime, timezone

        identity = {"run_id": "42", "run_attempt": "1", "head_sha": "a" * 40}
        jobs = [{"name": "macos", "run_id": 42, "run_attempt": 1,
                 "head_sha": "a" * 40, "started_at": "2026-12-17T00:00:00Z"}]
        with self.assertRaises(TimeoutError):
            workload_deadline.remaining_minutes(jobs, identity, datetime(2026, 12, 17, 2, 30, tzinfo=timezone.utc))
        with self.assertRaises(ValueError):
            workload_deadline.remaining_minutes(jobs, identity, datetime(2026, 12, 16, 23, 58, 44, tzinfo=timezone.utc))
        with self.assertRaises(ValueError):
            workload_deadline.remaining_minutes(jobs, identity, datetime(2026, 12, 16, 23, 59, 44, tzinfo=timezone.utc))
        with self.assertRaisesRegex(ValueError, "include timezone"):
            workload_deadline.remaining_minutes(jobs, identity, datetime(2026, 12, 17, 0, 1))
        with self.assertRaisesRegex(ValueError, "include timezone"):
            workload_deadline.remaining_evidence_minutes(jobs, identity, datetime(2026, 12, 17, 0, 1))
        with self.assertRaises(ValueError):
            workload_deadline.remaining_evidence_minutes(
                jobs, identity, datetime(2026, 12, 16, 23, 59, 44, tzinfo=timezone.utc)
            )

    def test_evidence_deadline_is_shared_and_floored_from_job_start(self):
        from datetime import datetime, timezone

        identity = {"run_id": "42", "run_attempt": "1", "head_sha": "a" * 40}
        jobs = [{"name": "macos", "run_id": 42, "run_attempt": 1,
                 "head_sha": "a" * 40, "started_at": "2026-12-17T00:00:00Z"}]
        now = datetime(2026, 12, 17, 2, 30, tzinfo=timezone.utc)
        self.assertEqual(workload_deadline.remaining_evidence_minutes(jobs, identity, now), 8)
        self.assertEqual(
            workload_deadline.remaining_evidence_minutes(jobs, identity, now, reserve_minutes=5),
            3,
        )
        with self.assertRaises(TimeoutError):
            workload_deadline.remaining_evidence_minutes(
                jobs, identity, datetime(2026, 12, 17, 2, 40, tzinfo=timezone.utc)
            )

    def test_evidence_reservations_keep_finalization_and_upload_headroom(self):
        from datetime import datetime, timedelta, timezone

        identity = {"run_id": "42", "run_attempt": "1", "head_sha": "a" * 40}
        jobs = [{"name": "macos", "run_id": 42, "run_attempt": 1,
                 "head_sha": "a" * 40, "started_at": "2026-12-17T00:00:00Z"}]
        start = datetime(2026, 12, 17, 0, 0, tzinfo=timezone.utc)
        workload_end = start + timedelta(minutes=150)
        self.assertEqual(workload_deadline.remaining_evidence_minutes(
            jobs, identity, workload_end, reserve_minutes=5
        ), 3)
        self.assertEqual(workload_deadline.remaining_evidence_minutes(
            jobs, identity, workload_end + timedelta(minutes=3), reserve_minutes=3
        ), 2)
        self.assertEqual(workload_deadline.remaining_evidence_minutes(
            jobs, identity, workload_end + timedelta(minutes=5), reserve_minutes=2
        ), 1)
        self.assertEqual(workload_deadline.remaining_evidence_minutes(
            jobs, identity, workload_end + timedelta(minutes=6)
        ), 2)

    def test_workload_deadline_rejects_changed_job_binding_and_malformed_time(self):
        from datetime import datetime, timezone

        identity = {
            "run_id": "42", "run_attempt": "1", "head_sha": "a" * 40,
            "job_id": "99", "started_at": "2026-12-17T00:00:00Z",
        }
        job = {"id": 99, "name": "macos", "run_id": 42, "run_attempt": 1,
               "head_sha": "a" * 40, "started_at": "2026-12-17T00:00:00Z"}
        now = datetime(2026, 12, 17, 0, 1, tzinfo=timezone.utc)
        self.assertGreater(workload_deadline.remaining_minutes([job], identity, now), 0)
        with self.assertRaisesRegex(ValueError, "id"):
            workload_deadline.remaining_minutes([{**job, "id": 100}], identity, now)
        with self.assertRaisesRegex(ValueError, "start timestamp changed"):
            workload_deadline.remaining_minutes(
                [{**job, "started_at": "2026-12-17T00:00:01Z"}], identity, now
            )
        with self.assertRaises(ValueError):
            workload_deadline.remaining_minutes(
                [{**job, "started_at": "not-a-timestamp"}],
                {**identity, "started_at": "not-a-timestamp"}, now,
            )

    def test_monotonic_deadline_is_anchored_to_github_job_start(self):
        from datetime import datetime, timezone

        deadline = workload_deadline.monotonic_workload_deadline(
            "2026-12-17T00:00:00Z",
            datetime(2026, 12, 17, 0, 1, tzinfo=timezone.utc),
            100.0,
        )
        self.assertEqual(deadline, 100.0 + 150 * 60 - 60 - workload_deadline.GUARD_SECONDS)
        with self.assertRaises(TimeoutError):
            workload_deadline.monotonic_workload_deadline(
                "2026-12-17T00:00:00Z",
                datetime(2026, 12, 17, 2, 30, tzinfo=timezone.utc),
                200.0,
            )
        with self.assertRaises(ValueError):
            workload_deadline.monotonic_workload_deadline(
                "2026-12-17T00:00:00Z",
                datetime(2026, 12, 16, 23, 59, 44, tzinfo=timezone.utc),
                200.0,
            )

    def test_supervisor_deadline_precedes_rounded_step_timeout_by_cleanup_reserve(self):
        from datetime import datetime, timezone

        job_start = "2026-12-17T00:00:00Z"
        now_wall = datetime(2026, 12, 17, 0, 10, tzinfo=timezone.utc)
        scheduled_step_deadline = 10_000.0 + 138 * 60
        deadline = workload_deadline.supervisor_workload_deadline(
            job_start,
            now_wall,
            10_000.0,
            scheduled_step_deadline,
        )
        self.assertEqual(
            deadline,
            min(
                workload_deadline.monotonic_workload_deadline(
                    job_start, now_wall, 10_000.0
                ),
                scheduled_step_deadline
                - workload_deadline.SUPERVISOR_CLEANUP_RESERVE_SECONDS,
            ),
        )
        self.assertEqual(
            scheduled_step_deadline - deadline,
            workload_deadline.SUPERVISOR_CLEANUP_RESERVE_SECONDS,
        )
        self.assertEqual(workload_deadline.SUPERVISOR_CLEANUP_RESERVE_SECONDS, 126.0)

    def test_app_guard_exports_monotonic_timeout_cutoff(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            output_path = Path(temporary_directory) / "github-output.txt"
            context = {
                "schemaVersion": 1, "repository": "danielbyon/PikaDex", "runId": "42",
                "runAttempt": "1", "jobId": "99", "jobName": "macos",
                "jobHeadSha": "b" * 40, "eventSha": "b" * 40,
                "workflowSha": "c" * 40, "workflowName": "PikaDex CI",
                "startedAt": "2026-12-17T00:00:00Z",
            }
            environment = {
                "GITHUB_RUN_ID": "42",
                "GITHUB_RUN_ATTEMPT": "1",
                "GITHUB_REPOSITORY": "danielbyon/PikaDex",
                "GITHUB_SHA": "b" * 40,
                "GITHUB_WORKFLOW_SHA": "c" * 40,
                "GITHUB_WORKFLOW": "PikaDex CI",
                "GITHUB_EVENT_NAME": "push",
                "PIKADEX_JOB_CONTEXT_JSON": json.dumps(context),
                "PIKADEX_JOB_HEAD_SHA": "b" * 40,
                "PIKADEX_JOB_ID": "99",
                "PIKADEX_JOB_STARTED_AT": "2026-12-17T00:00:00Z",
                "GITHUB_OUTPUT": str(output_path),
            }
            with patch.dict(os.environ, environment), \
                    patch.object(sys, "argv", ["workload_deadline.py", "--emit-step-deadline"]), \
                    patch.object(workload_deadline.urllib.request, "urlopen", side_effect=AssertionError("later guard must not call Jobs API")), \
                    patch.object(workload_deadline, "remaining_minutes", return_value=2), \
                    patch.object(workload_deadline.time, "monotonic", return_value=100.0):
                self.assertEqual(workload_deadline.main(), 0)

            self.assertEqual(
                output_path.read_text(encoding="utf-8").splitlines(),
                ["minutes=2", "step_deadline_monotonic=220.000000000"],
            )

    def test_job_context_binds_pr_head_event_and_workflow_shas(self):
        context = {
            "schemaVersion": 1, "repository": "danielbyon/PikaDex", "runId": "42",
            "runAttempt": "2", "jobId": "99", "jobName": "macos",
            "jobHeadSha": "a" * 40, "eventSha": "b" * 40,
            "workflowSha": "c" * 40, "workflowName": "PikaDex CI",
            "startedAt": "2026-12-17T00:00:00Z",
        }
        env = {
            "GITHUB_REPOSITORY": "danielbyon/PikaDex", "GITHUB_RUN_ID": "42",
            "GITHUB_RUN_ATTEMPT": "2", "GITHUB_SHA": "b" * 40,
            "GITHUB_WORKFLOW_SHA": "c" * 40, "GITHUB_WORKFLOW": "PikaDex CI",
            "GITHUB_EVENT_NAME": "pull_request", "PIKADEX_JOB_ID": "99",
            "PIKADEX_JOB_HEAD_SHA": "a" * 40, "PIKADEX_JOB_STARTED_AT": context["startedAt"],
        }
        payload = {"pull_request": {"head": {"sha": "a" * 40}}}
        identity, job = workload_deadline.job_context_identity(context, env, payload)
        self.assertEqual(identity["head_sha"], "a" * 40)
        self.assertEqual(job["started_at"], context["startedAt"])
        for bad_context, bad_payload in (
            ({**context, "runAttempt": "1"}, payload),
            ({**context, "jobId": "100"}, payload),
            ({**context, "jobName": "other"}, payload),
            ({**context, "repository": "someone/else"}, payload),
            ({**context, "eventSha": "d" * 40}, payload),
            ({**context, "workflowSha": "d" * 40}, payload),
            ({**context, "workflowName": "Other workflow"}, payload),
            ({**context, "jobHeadSha": "not-a-sha"}, payload),
            ({key: value for key, value in context.items() if key != "startedAt"}, payload),
            (context, {"pull_request": {"head": {"sha": "d" * 40}}}),
        ):
            with self.subTest(context=bad_context), self.assertRaises(ValueError):
                workload_deadline.job_context_identity(bad_context, env, bad_payload)

    def test_missing_or_malformed_job_context_fails_closed(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, "context is missing"):
                workload_deadline.job_context_from_environment()
        with patch.dict(os.environ, {"PIKADEX_JOB_CONTEXT_JSON": "{"}, clear=True):
            with self.assertRaises(json.JSONDecodeError):
                workload_deadline.job_context_from_environment()

    def test_supervisor_deadline_fails_closed_at_8850_seconds_after_dispatch_delay(self):
        from datetime import datetime, timezone

        # At 8,850 seconds the guard can issue one rounded minute. The app
        # step starts ten seconds after that cap was scheduled, leaving too
        # little time for bounded supervisor cleanup.
        guard_monotonic = 20_000.0
        scheduled_step_deadline = guard_monotonic + 60
        app_monotonic = guard_monotonic + 10
        with self.assertRaisesRegex(TimeoutError, "cleanup reserve"):
            workload_deadline.supervisor_workload_deadline(
                "2026-12-17T00:00:00Z",
                datetime(2026, 12, 17, 2, 27, 30, tzinfo=timezone.utc),
                app_monotonic,
                scheduled_step_deadline,
            )

    def test_supervisor_sends_term_before_deadline_and_preserves_exit_status(self):
        import time

        deadline = time.monotonic() + 0.15
        cooperative = (
            "import signal,time; "
            "signal.signal(signal.SIGTERM, lambda *_: exit(0)); time.sleep(30)"
        )
        result = workload_deadline.supervise_processes(
            [sys.executable, "-c", cooperative],
            lambda _pid: [sys.executable, "-c", cooperative],
            deadline,
            terminate_grace_seconds=0.5,
            poll_seconds=0.01,
        )
        self.assertTrue(result["deadline_reached"])
        self.assertTrue(result["verifier_timed_out"])
        self.assertFalse(result["forced_shutdown"])

        failed = workload_deadline.supervise_processes(
            [sys.executable, "-c", "raise SystemExit(7)"],
            lambda _pid: [sys.executable, "-c", "raise SystemExit(0)"],
            time.monotonic() + 5,
            terminate_grace_seconds=0.1,
            poll_seconds=0.01,
        )
        self.assertEqual(failed["verifier_status"], 7)
        self.assertFalse(failed["deadline_reached"])

    def test_supervisor_forces_term_ignoring_parent_and_stops_descendant(self):
        import time

        with tempfile.TemporaryDirectory(prefix="pikadex-process-tree-") as directory:
            root = Path(directory)
            child_pid = root / "child.pid"
            parent_pid = root / "parent.pid"
            term_marker = root / "child-term.txt"
            ready_marker = root / "child-term-ready.txt"
            child_code = (
                "import os,signal,sys,time; "
                f"open({str(child_pid)!r}, 'w').write(str(os.getpid())); "
                f"signal.signal(signal.SIGTERM, lambda *_: (open({str(term_marker)!r}, 'w').close(), os._exit(0))); "
                f"open({str(ready_marker)!r}, 'w').close(); "
                "time.sleep(30)"
            )
            parent_code = (
                "import os,signal,subprocess,sys,time; "
                f"child=subprocess.Popen([sys.executable, '-c', {child_code!r}]); "
                f"open({str(parent_pid)!r}, 'w').write(str(os.getpid())); "
                "signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)"
            )

            def observer_after_handler_ready(_pid):
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and not ready_marker.exists():
                    time.sleep(0.005)
                if not ready_marker.exists():
                    raise AssertionError("descendant TERM handler did not become ready")
                return [sys.executable, "-c", "import time; time.sleep(30)"]

            result = workload_deadline.supervise_processes(
                [sys.executable, "-c", parent_code],
                observer_after_handler_ready,
                time.monotonic() + 0.25,
                terminate_grace_seconds=0.2,
                poll_seconds=0.01,
            )
            self.assertTrue(result["verifier_timed_out"])
            self.assertTrue(result["forced_shutdown"])
            self.assertTrue(term_marker.is_file())
            self.assertTrue(parent_pid.is_file())
            self.assertTrue(child_pid.is_file())
            for pid_path in (parent_pid, child_pid):
                pid = int(pid_path.read_text())
                for _ in range(100):
                    state = subprocess.run(
                        ["ps", "-o", "stat=", "-p", str(pid)],
                        check=False,
                        capture_output=True,
                        text=True,
                    ).stdout.strip()
                    if not state or state.startswith("Z"):
                        break
                    time.sleep(0.01)
                self.assertTrue(not state or state.startswith("Z"), f"process {pid} remains alive: {state}")

    def test_group_leader_cleans_descendant_after_workload_parent_exits(self):
        import time

        with tempfile.TemporaryDirectory(prefix="pikadex-orphaned-descendant-") as directory:
            pid_file = Path(directory) / "descendant.pid"
            child_code = (
                "import os,signal,time; "
                f"open({str(pid_file)!r}, 'w').write(str(os.getpid())); "
                "signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)"
            )
            parent_code = (
                "import subprocess,sys; "
                f"subprocess.Popen([sys.executable, '-c', {child_code!r}])"
            )
            result = workload_deadline.supervise_processes(
                [sys.executable, "-c", parent_code],
                lambda _pid: [sys.executable, "-c", "raise SystemExit(0)"],
                time.monotonic() + 5,
                terminate_grace_seconds=0.1,
                poll_seconds=0.01,
            )
            self.assertEqual(result["verifier_status"], 0)
            self.assertTrue(result["deadline_reached"])
            self.assertFalse(result["verifier_timed_out"])
            self.assertTrue(result["verifier_residual_group"])
            pid = int(pid_file.read_text())
            for _ in range(100):
                state = subprocess.run(
                    ["ps", "-o", "stat=", "-p", str(pid)],
                    check=False,
                    capture_output=True,
                    text=True,
                ).stdout.strip()
                if not state or state.startswith("Z"):
                    break
                time.sleep(0.01)
            self.assertTrue(not state or state.startswith("Z"), f"descendant {pid} remains alive: {state}")

    def test_supervisor_preserves_verifier_status_while_descendant_cleanup_runs(self):
        import time

        with tempfile.TemporaryDirectory(prefix="pikadex-verifier-status-pipe-") as directory:
            pid_file = Path(directory) / "descendant.pid"
            ready_file = Path(directory) / "descendant.ready"
            descendant = (
                "import os,signal,time\n"
                "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                f"open({str(pid_file)!r}, 'w').write(str(os.getpid()))\n"
                f"open({str(ready_file)!r}, 'w').write('ready')\n"
                "time.sleep(30)\n"
            )
            verifier = (
                "import pathlib,subprocess,sys,time\n"
                f"subprocess.Popen([sys.executable, '-c', {descendant!r}])\n"
                f"ready=pathlib.Path({str(ready_file)!r})\n"
                "deadline=time.monotonic()+2\n"
                "while not ready.exists() and time.monotonic()<deadline:\n time.sleep(0.01)\n"
                "if not ready.exists(): raise SystemExit(71)\n"
                "raise SystemExit(7)\n"
            )
            result = workload_deadline.supervise_processes(
                [sys.executable, "-c", verifier],
                lambda _pid: [sys.executable, "-c", "import time; time.sleep(30)"],
                time.monotonic() + 2.5,
                terminate_grace_seconds=0.1,
                poll_seconds=0.01,
            )
            self.assertEqual(result["verifier_status"], 7)
            self.assertTrue(result["deadline_reached"])
            self.assertFalse(result["verifier_timed_out"])
            self.assertTrue(result["forced_shutdown"])
            self.assertTrue(result["verifier_residual_group"])
            pid = int(pid_file.read_text())
            for _ in range(100):
                state = subprocess.run(
                    ["ps", "-o", "stat=", "-p", str(pid)],
                    check=False,
                    capture_output=True,
                    text=True,
                ).stdout.strip()
                if not state or state.startswith("Z"):
                    break
                time.sleep(0.01)
            self.assertTrue(not state or state.startswith("Z"), f"descendant {pid} remains alive: {state}")

    def test_supervisor_reports_successful_verifier_status_before_descendant_cleanup(self):
        import time

        with tempfile.TemporaryDirectory(prefix="pikadex-success-verifier-status-") as directory:
            pid_file = Path(directory) / "descendant.pid"
            ready_file = Path(directory) / "descendant.ready"
            descendant = (
                "import os,signal,time\n"
                "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                f"open({str(pid_file)!r}, 'w').write(str(os.getpid()))\n"
                f"open({str(ready_file)!r}, 'w').write('ready')\n"
                "time.sleep(30)\n"
            )
            verifier = (
                "import pathlib,subprocess,sys,time\n"
                f"subprocess.Popen([sys.executable, '-c', {descendant!r}])\n"
                f"ready=pathlib.Path({str(ready_file)!r})\n"
                "deadline=time.monotonic()+2\n"
                "while not ready.exists() and time.monotonic()<deadline:\n time.sleep(0.01)\n"
                "if not ready.exists(): raise SystemExit(71)\n"
                "raise SystemExit(0)\n"
            )
            result = workload_deadline.supervise_processes(
                [sys.executable, "-c", verifier],
                lambda _pid: [sys.executable, "-c", "raise SystemExit(0)"],
                time.monotonic() + 2.5,
                terminate_grace_seconds=0.1,
                poll_seconds=0.01,
            )
            self.assertEqual(result["verifier_status"], 0)
            self.assertTrue(result["deadline_reached"])
            self.assertFalse(result["verifier_timed_out"])
            self.assertTrue(result["forced_shutdown"])
            self.assertTrue(result["verifier_residual_group"])
            pid = int(pid_file.read_text())
            for _ in range(100):
                state = subprocess.run(
                    ["ps", "-o", "stat=", "-p", str(pid)],
                    check=False,
                    capture_output=True,
                    text=True,
                ).stdout.strip()
                if not state or state.startswith("Z"):
                    break
                time.sleep(0.01)
            self.assertTrue(not state or state.startswith("Z"), f"process {pid} remains alive: {state}")

    def test_supervisor_status_pipe_matches_signal_normalized_wrapper_status(self):
        import time

        result = workload_deadline.supervise_processes(
            [sys.executable, "-c", "import os,signal; os.kill(os.getpid(), signal.SIGTERM)"],
            lambda _pid: [sys.executable, "-c", "pass"],
            time.monotonic() + 5,
            terminate_grace_seconds=0.1,
            poll_seconds=0.01,
        )
        self.assertEqual(result["verifier_status"], 128 + signal.SIGTERM)
        self.assertFalse(result["deadline_reached"])
        self.assertFalse(result["verifier_timed_out"])
        self.assertFalse(result["verifier_residual_group"])

    def test_supervisor_rereads_status_pipe_when_wrapper_exits_after_empty_read(self):
        import time

        original_pipe = os.pipe
        original_read = os.read
        original_observed = workload_deadline.observed_returncode_without_reaping
        status_read_fd = None
        initial_read_refused = False

        def capture_supervisor_pipe():
            nonlocal status_read_fd
            descriptors = original_pipe()
            if status_read_fd is None:
                status_read_fd = descriptors[0]
                # Restore the shared os module immediately so subprocess
                # internals and unrelated pipes retain normal behavior.
                workload_deadline.os.pipe = original_pipe
            return descriptors

        def delay_initial_status_read(fd, size):
            nonlocal initial_read_refused
            if fd == status_read_fd and not initial_read_refused:
                initial_read_refused = True
                raise BlockingIOError()
            return original_read(fd, size)

        def observe_wrapper_after_status_write(process):
            if (initial_read_refused
                    and "PIPE_RACE_VERIFIER" in repr(getattr(process, "args", ""))):
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    status = original_observed(process)
                    if status is not None:
                        return status
                    time.sleep(0.001)
                raise AssertionError("verifier wrapper did not exit after writing its status")
            return original_observed(process)

        with patch.object(workload_deadline.os, "pipe", side_effect=capture_supervisor_pipe), \
                patch.object(workload_deadline.os, "read", side_effect=delay_initial_status_read), \
                patch.object(
                    workload_deadline,
                    "observed_returncode_without_reaping",
                    side_effect=observe_wrapper_after_status_write,
                ):
            result = workload_deadline.supervise_processes(
                [sys.executable, "-c", "raise SystemExit(0) # PIPE_RACE_VERIFIER"],
                lambda _pid: [sys.executable, "-c", "pass"],
                time.monotonic() + 5,
                terminate_grace_seconds=0.1,
                poll_seconds=0.01,
            )

        self.assertTrue(initial_read_refused)
        self.assertEqual(result["verifier_status"], 0)
        self.assertFalse(result["deadline_reached"])
        self.assertFalse(result["verifier_timed_out"])
        self.assertFalse(result["verifier_residual_group"])

    def test_supervisor_rereads_status_pipe_after_bounded_group_cleanup(self):
        import time

        original_pipe = os.pipe
        original_read = os.read
        original_observed = workload_deadline.observed_returncode_without_reaping
        original_active = workload_deadline.process_group_active
        original_stop = workload_deadline.stop_process_groups
        status_read_fd = None
        initial_read_refused = False
        active_branch_forced = False

        def capture_supervisor_pipe():
            nonlocal status_read_fd
            descriptors = original_pipe()
            if status_read_fd is None:
                status_read_fd = descriptors[0]
                workload_deadline.os.pipe = original_pipe
            return descriptors

        def delay_initial_status_read(fd, size):
            nonlocal initial_read_refused
            if fd == status_read_fd and not initial_read_refused:
                initial_read_refused = True
                raise BlockingIOError()
            return original_read(fd, size)

        def observe_wrapper_after_status_write(process):
            if (initial_read_refused
                    and "PIPE_CLEANUP_RACE_VERIFIER" in repr(getattr(process, "args", ""))):
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    status = original_observed(process)
                    if status is not None:
                        return status
                    time.sleep(0.001)
                raise AssertionError("verifier wrapper did not exit after writing its status")
            return original_observed(process)

        def expose_active_cleanup_branch_once(process):
            nonlocal active_branch_forced
            if (not active_branch_forced
                    and "PIPE_CLEANUP_RACE_VERIFIER" in repr(getattr(process, "args", ""))):
                active_branch_forced = True
                return True
            return original_active(process)

        with patch.object(workload_deadline.os, "pipe", side_effect=capture_supervisor_pipe), \
                patch.object(workload_deadline.os, "read", side_effect=delay_initial_status_read), \
                patch.object(
                    workload_deadline,
                    "observed_returncode_without_reaping",
                    side_effect=observe_wrapper_after_status_write,
                ), \
                patch.object(
                    workload_deadline,
                    "process_group_active",
                    side_effect=expose_active_cleanup_branch_once,
                ), \
                patch.object(
                    workload_deadline,
                    "stop_process_groups",
                    side_effect=original_stop,
                ):
            result = workload_deadline.supervise_processes(
                [sys.executable, "-c", "raise SystemExit(0) # PIPE_CLEANUP_RACE_VERIFIER"],
                lambda _pid: [sys.executable, "-c", "pass"],
                time.monotonic() + 5,
                terminate_grace_seconds=0.1,
                poll_seconds=0.01,
            )

        self.assertTrue(initial_read_refused)
        self.assertTrue(active_branch_forced)
        self.assertEqual(result["verifier_status"], 0)
        self.assertFalse(result["deadline_reached"])
        self.assertFalse(result["verifier_timed_out"])
        self.assertFalse(result["verifier_residual_group"])

    def test_reaped_group_leader_and_unavailable_lookup_fail_without_signaling(self):
        leader = subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True)
        self.assertEqual(leader.wait(timeout=5), 0)
        with patch.object(workload_deadline, "active_process_group_members", return_value=None), \
                patch.object(workload_deadline.os, "killpg") as kill_group:
            with self.assertRaisesRegex(RuntimeError, "cleanup could not be verified"):
                workload_deadline.stop_process_groups([leader], 0, 0.01)
            kill_group.assert_not_called()

    def test_process_group_lookup_reports_only_fixed_failure_categories(self):
        from subprocess import CalledProcessError, TimeoutExpired
        from types import SimpleNamespace

        cases = (
            (TimeoutExpired(["ps"], 5), "timeout"),
            (FileNotFoundError("private path must not escape"), "launch_or_exit"),
            (CalledProcessError(2, ["ps"], stderr="private output must not escape"), "launch_or_exit"),
            (None, "malformed_output"),
        )
        for failure, expected_category in cases:
            with self.subTest(category=expected_category, failure=type(failure).__name__ if failure else "malformed"):
                with patch.object(
                    workload_deadline.subprocess,
                    "run",
                    side_effect=failure if failure is not None else None,
                    return_value=SimpleNamespace(stdout="malformed"),
                ):
                    with self.assertRaises(workload_deadline.ProcessGroupLookupFailure) as raised:
                        workload_deadline.active_process_group_members(12345)
                self.assertEqual(raised.exception.category, expected_category)
                self.assertEqual(str(raised.exception), f"process-group lookup {expected_category}")
                self.assertIsNone(raised.exception.__cause__)
                self.assertTrue(raised.exception.__suppress_context__)

    def test_process_group_lookup_keeps_valid_empty_snapshot_distinct(self):
        from types import SimpleNamespace

        with patch.object(
            workload_deadline.subprocess,
            "run",
            return_value=SimpleNamespace(stdout=""),
        ):
            self.assertEqual(workload_deadline.active_process_group_members(12345), [])

    def test_leader_exit_between_waitid_and_membership_snapshot_is_rechecked(self):
        from types import SimpleNamespace

        leader = SimpleNamespace(pid=4321, returncode=None, _pokedex_group_retired=False)
        with patch.object(workload_deadline, "observed_returncode_without_reaping",
                          side_effect=[None, 0]) as observe, \
                patch.object(workload_deadline, "active_process_group_members", return_value=[]):
            self.assertFalse(workload_deadline.process_group_active(leader))
        self.assertEqual(observe.call_count, 2)

    def test_owned_unreaped_session_allows_bounded_escalation_but_lookup_stays_failure(self):
        import time

        child = subprocess.Popen(
            [sys.executable, "-c", "import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)"],
            start_new_session=True,
        )
        workload_deadline.bind_owned_session_leader(child)
        time.sleep(0.1)
        real_signal = workload_deadline.signal_group
        sent = []

        def record_signal(pgid, signum):
            sent.append((pgid, signum))
            real_signal(pgid, signum)

        try:
            with patch.object(workload_deadline, "active_process_group_members", return_value=None), \
                    patch.object(workload_deadline, "signal_group", side_effect=record_signal):
                with self.assertRaisesRegex(RuntimeError, "could not be verified"):
                    workload_deadline.stop_process_groups([child], 0.02, 0.01)
            self.assertEqual([sig for _, sig in sent], [signal.SIGTERM, signal.SIGKILL])
            self.assertTrue(all(pgid == child.pid for pgid, _ in sent))
        finally:
            child.wait(timeout=5)

    def test_owned_group_refuses_signal_if_kernel_identity_check_fails(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True)
        workload_deadline.bind_owned_session_leader(child)
        try:
            with patch.object(workload_deadline.os, "getsid", side_effect=OSError("unavailable")), \
                    patch.object(workload_deadline.os, "killpg") as kill_group:
                with self.assertRaisesRegex(RuntimeError, "not currently verifiable"):
                    workload_deadline.signal_owned_group(child, signal.SIGTERM)
                kill_group.assert_not_called()
        finally:
            child.kill()
            child.wait(timeout=5)

    def test_exited_unreaped_leader_requires_fresh_os_identity_before_signal(self):
        import time

        child = subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True)
        workload_deadline.bind_owned_session_leader(child)
        try:
            deadline = time.monotonic() + 5
            while workload_deadline.observed_returncode_without_reaping(child) is None:
                if time.monotonic() >= deadline:
                    self.fail("child did not exit within the test bound")
                time.sleep(0.01)
            # Simulate an OS that can no longer verify the exited leader's IDs.
            with patch.object(workload_deadline.os, "getpgid", side_effect=ProcessLookupError), \
                    patch.object(workload_deadline.os, "killpg") as kill_group:
                with self.assertRaisesRegex(RuntimeError, "not currently verifiable"):
                    workload_deadline.signal_owned_group(child, signal.SIGTERM)
                kill_group.assert_not_called()
        finally:
            if child.returncode is None:
                child.wait(timeout=5)

    def test_supervisor_does_not_start_children_after_deadline(self):
        import time

        with patch.object(workload_deadline.subprocess, "Popen") as popen:
            result = workload_deadline.supervise_processes(
                [sys.executable, "-c", "pass"], lambda _pid: self.fail("observer launched"),
                time.monotonic() - 1,
            )
        popen.assert_not_called()
        self.assertTrue(result["deadline_reached"])
        self.assertEqual(result["verifier_status"], 125)

    def test_supervisor_checks_deadline_after_verifier_before_observer(self):
        import time

        real_monotonic = time.monotonic
        ticks = iter((10.0, 12.0))

        def monotonic():
            return next(ticks, real_monotonic())

        observer_factory = Mock(side_effect=lambda _pid: [sys.executable, "-c", "pass"])
        with patch.object(workload_deadline.time, "monotonic", side_effect=monotonic):
            result = workload_deadline.supervise_processes(
                [sys.executable, "-c", "import time; time.sleep(30)"], observer_factory, 11.0,
                terminate_grace_seconds=0.1, poll_seconds=0.01,
            )
        observer_factory.assert_not_called()
        self.assertTrue(result["deadline_reached"])
        self.assertTrue(result["verifier_timed_out"])

    def test_supervisor_checks_deadline_after_observer_factory_before_spawn(self):
        import time

        real_monotonic = time.monotonic
        clock_offset = [0.0]
        spawned = []
        real_popen = subprocess.Popen

        def capture_popen(*args, **kwargs):
            process = real_popen(*args, **kwargs)
            argv = args[0] if args else kwargs.get("args", [])
            if (isinstance(argv, (list, tuple)) and len(argv) >= 3
                    and argv[1] == workload_deadline.__file__
                    and argv[2] == "--process-group-wrapper"):
                spawned.append(process)
            return process

        def make_observer(_pid):
            clock_offset[0] = 10.0
            return [sys.executable, "-c", "pass"]

        with patch.object(workload_deadline.time, "monotonic",
                          side_effect=lambda: real_monotonic() + clock_offset[0]), \
                patch.object(workload_deadline.subprocess, "Popen", side_effect=capture_popen):
            result = workload_deadline.supervise_processes(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                make_observer,
                real_monotonic() + 5,
                terminate_grace_seconds=0.1,
                poll_seconds=0.01,
            )
        self.assertEqual(len(spawned), 1, "observer must not spawn after factory consumes deadline")
        self.assertEqual(result["observer_status"], 125)
        self.assertTrue(result["deadline_reached"])
        self.assertTrue(result["verifier_timed_out"])

    def test_supervisor_interrupt_during_observer_factory_is_not_timeout(self):
        import time

        spawned = []
        real_popen = subprocess.Popen

        def capture_popen(*args, **kwargs):
            process = real_popen(*args, **kwargs)
            argv = args[0] if args else kwargs.get("args", [])
            if (isinstance(argv, (list, tuple)) and len(argv) >= 3
                    and argv[1] == workload_deadline.__file__
                    and argv[2] == "--process-group-wrapper"):
                spawned.append(process)
            return process

        def interrupt_factory(_pid):
            signal.raise_signal(signal.SIGINT)
            return [sys.executable, "-c", "pass"]

        try:
            with patch.object(workload_deadline.subprocess, "Popen", side_effect=capture_popen):
                result = workload_deadline.supervise_processes(
                    [sys.executable, "-c", "import time; time.sleep(30)"],
                    interrupt_factory,
                    time.monotonic() + 10,
                    terminate_grace_seconds=0.05,
                    poll_seconds=0.01,
                )
            self.assertEqual(len(spawned), 1, "observer must not spawn after interruption")
            self.assertTrue(result["interrupted"])
            self.assertFalse(result["deadline_reached"])
            self.assertFalse(result["verifier_timed_out"])
        finally:
            for process in spawned:
                if process.poll() is None:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.wait(timeout=5)

    def test_completion_notification_failure_preserves_known_verifier_failure(self):
        import time

        with tempfile.TemporaryDirectory(prefix="pikadex-completion-rendezvous-") as directory:
            record = Path(directory) / "completion.json"
            with patch.object(workload_deadline, "publish_verifier_completion",
                              side_effect=OSError("synthetic notification failure")):
                result = workload_deadline.supervise_processes(
                    [sys.executable, "-c", "raise SystemExit(7)"],
                    lambda _pid: [sys.executable, "-c", "raise SystemExit(0)"],
                    time.monotonic() + 5,
                    poll_seconds=0.01,
                    completion_record=record,
                    completion_binding={"run_id": "42", "run_attempt": "1", "job_id": "9"},
                )
            self.assertEqual(result["verifier_status"], 7)
            self.assertEqual(result["observer_status"], 0)
            self.assertIn("synthetic notification failure", result["completion_notification_error"])

    def test_supervisor_cleans_safe_child_when_sibling_identity_is_refused(self):
        import time

        spawned = []
        real_popen = subprocess.Popen
        real_members = workload_deadline.active_process_group_members
        real_signal_owned_group = workload_deadline.signal_owned_group

        def capture_popen(*args, **kwargs):
            process = real_popen(*args, **kwargs)
            argv = args[0] if args else kwargs.get("args", [])
            if (isinstance(argv, (list, tuple)) and len(argv) >= 3
                    and argv[1] == workload_deadline.__file__
                    and argv[2] == "--process-group-wrapper"):
                spawned.append(process)
            return process

        def members(process_id):
            if spawned and process_id == spawned[0].pid:
                return None
            if len(spawned) > 1 and process_id == spawned[1].pid:
                return [process_id] if spawned[1].poll() is None else []
            return real_members(process_id)

        def signal_owned(process, signum):
            if spawned and process.pid == spawned[0].pid:
                raise RuntimeError("test refuses verifier identity")
            return real_signal_owned_group(process, signum)

        try:
            with patch.object(workload_deadline.subprocess, "Popen", side_effect=capture_popen), \
                    patch.object(workload_deadline, "active_process_group_members", side_effect=members), \
                    patch.object(workload_deadline, "signal_owned_group", side_effect=signal_owned), \
                    patch.object(workload_deadline, "GROUP_KILL_WAIT_SECONDS", 0.05):
                with self.assertRaisesRegex(RuntimeError, "cleanup could not be verified"):
                    workload_deadline.supervise_processes(
                        [sys.executable, "-c", "import time; time.sleep(30)"],
                        lambda _pid: [sys.executable, "-c", "import time; time.sleep(30)"],
                        time.monotonic() + 0.1,
                        terminate_grace_seconds=0.05,
                        poll_seconds=0.01,
                    )
            self.assertEqual(len(spawned), 2)
            self.assertIsNotNone(spawned[1].poll(), "safe sibling must still be stopped")
        finally:
            for process in spawned:
                if process.poll() is None:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.wait(timeout=5)

    def test_wrapper_bounds_unavailable_membership_without_group_signal(self):
        from contextlib import redirect_stderr
        from io import StringIO

        diagnostic = StringIO()
        with patch.object(workload_deadline, "GROUP_DRAIN_SECONDS", 0.02), \
                patch.object(
                    workload_deadline,
                    "active_process_group_members",
                    side_effect=workload_deadline.ProcessGroupLookupFailure("timeout"),
                ), \
                patch.object(workload_deadline, "signal_group") as signal_group, \
                redirect_stderr(diagnostic):
            status = workload_deadline._process_group_wrapper([sys.executable, "-c", "pass"])
        self.assertEqual(status, 125)
        signal_group.assert_not_called()
        self.assertEqual(diagnostic.getvalue(), "process-group lookup timeout\n")

    def test_supervisor_reports_membership_uncertainty_as_failure(self):
        import time

        spawned = []
        real_popen = subprocess.Popen
        real_signal_group = workload_deadline.signal_group
        signals = []

        def capture_popen(*args, **kwargs):
            process = real_popen(*args, **kwargs)
            argv = args[0] if args else kwargs.get("args", [])
            if (isinstance(argv, (list, tuple)) and len(argv) >= 3
                    and argv[1] == workload_deadline.__file__
                    and argv[2] == "--process-group-wrapper"):
                spawned.append(process)
            return process

        def record_signal(group_id, signum):
            signals.append((group_id, signum))
            return real_signal_group(group_id, signum)

        with patch.object(workload_deadline, "active_process_group_members", return_value=None), \
                patch.object(workload_deadline.subprocess, "Popen", side_effect=capture_popen), \
                patch.object(workload_deadline, "signal_group", side_effect=record_signal), \
                patch.object(workload_deadline, "GROUP_KILL_WAIT_SECONDS", 0.05):
            try:
                with self.assertRaisesRegex(RuntimeError, "could not be verified"):
                    workload_deadline.supervise_processes(
                        [sys.executable, "-c", "import time; time.sleep(30)"],
                        lambda _pid: [sys.executable, "-c", "import time; time.sleep(30)"],
                        time.monotonic() + 5,
                        poll_seconds=0.01,
                    )
                self.assertTrue(signals)
                self.assertTrue(all(group_id in {p.pid for p in spawned} for group_id, _ in signals))
                self.assertIn(signal.SIGTERM, {signum for _, signum in signals})
            finally:
                for process in spawned:
                    if process.poll() is None:
                        try:
                            os.killpg(process.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        process.wait(timeout=5)

    def test_ci_workflow_guards_every_workload_and_evidence_action(self):
        workflow = (Path(__file__).resolve().parents[2] / ".github/workflows/ci.yml").read_text(
            encoding="utf-8"
        )
        names = [line.strip()[len("- name: "):] for line in workflow.splitlines()
                 if line.startswith("      - name: ")]
        blocks = {}
        for index, name in enumerate(names):
            start = workflow.index(f"      - name: {name}")
            next_start = (workflow.index("\n      - name:", start + 1)
                          if index + 1 < len(names) else len(workflow))
            blocks[name] = workflow[start:next_start]

        guarded = {
            "Establish release verifier ownership marker": ("Guard verifier ownership setup", "guard_root", False),
            "Verify Xcode 27.2": ("Guard Xcode selection", "guard_xcode", False),
            "Run release verifier Python tests": ("Guard Python verifier tests", "guard_python", False),
            "Prepare catalog cache fingerprint": ("Guard catalog preparation", "guard_prepare", False),
            "Restore catalog cache": ("Guard catalog cache restore", "guard_cache_restore", False),
            "Verify or generate catalog": ("Guard catalog verification", "guard_catalog", False),
            "Save verified catalog cache": ("Guard catalog cache save", "guard_cache_save", False),
            "Upload catalog-stage qualification evidence": ("Guard catalog-stage evidence upload", "guard_catalog_upload", False),
            "Build app and run canonical suites": ("Guard canonical app verification", "guard_app", False),
            "Capture hosted simulator diagnostics": ("Guard hosted simulator diagnostics", "guard_capture", True),
            "Clean disposable simulator": ("Guard early simulator cleanup", "guard_cleanup", False),
            "Finalize verification evidence": ("Guard evidence finalization", "guard_finalize", True),
            "Collect simulator failure logs": ("Guard simulator failure log collection", "guard_collect", True),
            "Upload verification evidence": ("Guard final evidence upload", "guard_upload", True),
        }
        for action, (guard, guard_id, evidence) in guarded.items():
            with self.subTest(action=action):
                self.assertEqual(names.index(action) - 1, names.index(guard))
                action_block = blocks[action]
                guard_block = blocks[guard]
                self.assertIn(f"id: {guard_id}", guard_block)
                self.assertIn("Scripts/workload_deadline.py", guard_block)
                self.assertEqual("--evidence" in guard_block, evidence)
                self.assertIn(f"steps.{guard_id}.outcome == 'success'", action_block)
                self.assertIn(f"steps.{guard_id}.outputs.minutes", action_block)
                self.assertIn(f"fromJSON(steps.{guard_id}.outputs.minutes)", action_block)

        self.assertIn("timeout-minutes: 160", workflow)
        supervisor = blocks["Build app and run canonical suites"]
        self.assertIn("run: python3 Scripts/workload_deadline.py --supervise-app", supervisor)
        self.assertIn("PIKADEX_JOB_ID: ${{ steps.initial_budget.outputs.job_id }}", supervisor)
        self.assertIn("PIKADEX_JOB_STARTED_AT: ${{ steps.initial_budget.outputs.started_at }}", supervisor)
        self.assertIn(
            "PIKADEX_APP_STEP_DEADLINE_MONOTONIC: ${{ steps.guard_app.outputs.step_deadline_monotonic }}",
            supervisor,
        )
        self.assertIn("run: python3 Scripts/workload_deadline.py --emit-step-deadline",
                      blocks["Guard canonical app verification"])
        self.assertEqual(workflow.count("--emit-step-deadline"), 2)
        self.assertNotIn("wait \"$verifier_pid\"", supervisor)
        initial = blocks["Verify job workload budget"]
        self.assertIn("timeout-minutes: 1", initial)
        self.assertIn(
            "permissions:\n  contents: read\n\njobs:\n  macos:\n    permissions:\n      actions: read\n      contents: read",
            workflow,
        )
        self.assertEqual(workflow.count("GITHUB_TOKEN: ${{ github.token }}"), 1)
        self.assertIn("GITHUB_TOKEN: ${{ github.token }}", initial)
        self.assertIn('"Authorization": f"Bearer {token}"', initial)
        self.assertIn("urllib.request.build_opener(RejectRedirects())", initial)
        self.assertIn('("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT")', initial)
        self.assertIn('workflow_sha = os.environ["GITHUB_SHA"]', initial)
        self.assertIn('workflow_definition_sha = os.environ.get("GITHUB_WORKFLOW_SHA")', initial)
        self.assertIn('output.write(f"job_context=', initial)
        self.assertIn('expected_head = event["pull_request"]["head"]["sha"]', initial)
        self.assertIn('job.get("head_sha") != expected_head', initial)
        self.assertIn('output.write(f"workflow_sha={workflow_sha}\\n")', initial)
        self.assertIn("started_at = job.get(\"started_at\")", initial)
        self.assertIn("150 * 60 - max(0, elapsed) - 75", initial)
        self.assertIn("not isinstance(started_at, str)", initial)
        self.assertIn("output.write(f\"job_id={job['id']}\\n\")", initial)
        checkout = blocks["Check out source"]
        self.assertEqual(names.index("Check out source") - 1, names.index("Verify job workload budget"))
        self.assertIn("steps.initial_budget.outcome == 'success'", checkout)
        self.assertIn("steps.initial_budget.outputs.minutes", checkout)
        self.assertIn("fromJSON(steps.initial_budget.outputs.minutes)", checkout)
        for name, block in blocks.items():
            if name.startswith("Guard ") and "Scripts/workload_deadline.py" in block:
                self.assertIn("PIKADEX_JOB_ID: ${{ steps.initial_budget.outputs.job_id }}", block)
                self.assertIn("PIKADEX_JOB_STARTED_AT: ${{ steps.initial_budget.outputs.started_at }}", block)
                self.assertIn("PIKADEX_JOB_CONTEXT_JSON: ${{ steps.initial_budget.outputs.job_context }}", block)
        self.assertIn("--max-minutes 10", blocks["Guard catalog cache restore"])
        self.assertIn("--max-minutes 10", blocks["Guard catalog cache save"])
        self.assertIn("--max-minutes 1 --reserve-minutes 5", blocks["Guard hosted simulator diagnostics"])
        cleanup_guard = blocks["Guard early simulator cleanup"]
        self.assertIn("--minimum-minutes 15 --max-minutes 14 --emit-step-deadline", cleanup_guard)
        self.assertIn("PIKADEX_SIMULATOR_CLEANUP_DEADLINE_MONOTONIC", blocks["Clean disposable simulator"])
        self.assertLess(names.index("Capture hosted simulator diagnostics"), names.index("Clean disposable simulator"))
        self.assertLess(names.index("Clean disposable simulator"), names.index("Finalize verification evidence"))
        self.assertLess(names.index("Finalize verification evidence"), names.index("Upload verification evidence"))
        self.assertIn("--max-minutes 2 --reserve-minutes 3", blocks["Guard evidence finalization"])
        self.assertIn("--max-minutes 1 --reserve-minutes 2", blocks["Guard simulator failure log collection"])
        self.assertIn("--max-minutes 2", blocks["Guard final evidence upload"])
        self.assertNotIn("continue-on-error", blocks["Guard evidence finalization"])
        self.assertNotIn("continue-on-error", blocks["Finalize verification evidence"])
        self.assertNotIn("continue-on-error", blocks["Guard final evidence upload"])
        self.assertNotIn("continue-on-error", blocks["Upload verification evidence"])
        for optional_guard in (
            "Guard catalog cache restore",
            "Guard catalog cache save",
            "Guard catalog-stage evidence upload",
            "Guard hosted simulator diagnostics",
            "Guard simulator failure log collection",
        ):
            self.assertIn("continue-on-error: true", blocks[optional_guard])
        self.assertIn("if-no-files-found: error", blocks["Upload verification evidence"])
        self.assertIn("always()", blocks["Upload verification evidence"])
        for name, block in blocks.items():
            if name.startswith("Guard "):
                self.assertIn("timeout-minutes: 1", block)
        self.assertIn("continue-on-error: true", blocks["Save verified catalog cache"])
        self.assertIn("continue-on-error: true", blocks["Upload catalog-stage qualification evidence"])
        self.assertIn("continue-on-error: true", blocks["Collect simulator failure logs"])
        self.assertIn("always()", blocks["Finalize verification evidence"])

    def _run_initial_budget_inline_step(self, token, opener_behavior):
        workflow = (Path(__file__).resolve().parents[2] / ".github/workflows/ci.yml").read_text(
            encoding="utf-8"
        )
        start = workflow.index("      - name: Verify job workload budget")
        end = workflow.index("\n      - name:", start + 1)
        step = workflow[start:end]
        shell_lines = step.split("        run: |\n", 1)[1].splitlines()
        self.assertEqual(shell_lines[0].strip(), "python3 - <<'PY'")
        heredoc_end = next(index for index, line in enumerate(shell_lines[1:], 1)
                           if line.strip() == "PY")
        script = textwrap.dedent("\n".join(shell_lines[1:heredoc_end]))
        token_value = token
        expected_head = "a" * 40
        merge_sha = "b" * 40
        event = {"pull_request": {"head": {"sha": expected_head}}}
        output = self.root / "initial-budget-output"
        event_path = self.root / "initial-budget-event.json"
        self.root.mkdir(parents=True, exist_ok=True)
        event_path.write_text(json.dumps(event), encoding="utf-8")
        environment = {
            "GITHUB_RUN_ID": "50123456789",
            "GITHUB_RUN_ATTEMPT": "2",
            "GITHUB_SHA": merge_sha,
            "GITHUB_WORKFLOW_SHA": "c" * 40,
            "GITHUB_REPOSITORY": "danielbyon/PikaDex",
            "GITHUB_WORKFLOW": "PikaDex CI",
            "GITHUB_EVENT_NAME": "pull_request",
            "GITHUB_EVENT_PATH": str(event_path),
            "GITHUB_OUTPUT": str(output),
        }
        if token_value is not None:
            environment["GITHUB_TOKEN"] = token_value
        requests = []
        redirect_handlers = []

        class Response(io.BytesIO):
            status = 200

        class FakeOpener:
            def open(self, request, timeout):
                requests.append((request, timeout))
                response = opener_behavior(request, timeout, redirect_handlers)
                return Response(response) if isinstance(response, bytes) else response

        def build_fake_opener(handler):
            redirect_handlers.append(handler)
            return FakeOpener()

        stdout = io.StringIO()
        stderr = io.StringIO()
        exit_reason = None
        with (
            patch.dict(os.environ, environment, clear=True),
            patch("urllib.request.build_opener", side_effect=build_fake_opener),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            try:
                exec(compile(script, "ci.yml:initial_budget", "exec"), {"__name__": "__main__"})
            except SystemExit as error:
                exit_reason = error.code
        contents = output.read_text(encoding="utf-8") if output.exists() else ""
        return exit_reason, contents, stdout.getvalue(), stderr.getvalue(), requests, redirect_handlers

    def test_initial_budget_inline_step_authenticates_exact_response(self):
        token = "synthetic-read-token"

        def respond(request, timeout, _handlers):
            from datetime import datetime, timedelta, timezone

            payload = {
                "total_count": 1,
                "jobs": [{
                    "id": 987654321,
                    "run_id": 50123456789,
                    "run_attempt": 2,
                    "name": "macos",
                    "workflow_name": "PikaDex CI",
                    "head_sha": "a" * 40,
                    "started_at": (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat(),
                }],
            }
            return json.dumps(payload).encode("utf-8")

        exit_reason, contents, stdout, stderr, requests, handlers = self._run_initial_budget_inline_step(
            token, respond
        )
        self.assertIsNone(exit_reason)
        self.assertEqual(len(requests), 1)
        request, timeout = requests[0]
        self.assertEqual(
            request.full_url,
            "https://api.github.com/repos/danielbyon/PikaDex/actions/runs/50123456789/attempts/2/jobs?per_page=100",
        )
        self.assertEqual(request.get_header("Authorization"), f"Bearer {token}")
        self.assertEqual(timeout, 5)
        self.assertEqual(len(handlers), 1)
        self.assertGreater(int(next(line.split("=", 1)[1] for line in contents.splitlines()
                                    if line.startswith("minutes="))), 0)
        self.assertIn("job_id=987654321\n", contents)
        context = json.loads(next(line.split("=", 1)[1] for line in contents.splitlines()
                                  if line.startswith("job_context=")))
        self.assertEqual(context["jobHeadSha"], "a" * 40)
        self.assertEqual(context["eventSha"], "b" * 40)
        self.assertNotIn(token, contents + stdout + stderr)

    def test_initial_budget_inline_step_rejects_missing_or_rejected_token_without_fallback(self):
        calls = []

        def should_not_open(request, timeout, _handlers):
            calls.append((request, timeout))
            return Response(b"{}")

        exit_reason, contents, stdout, stderr, requests, handlers = self._run_initial_budget_inline_step(
            None, should_not_open
        )
        self.assertEqual(exit_reason, "GitHub API credential is missing or malformed")
        self.assertEqual(requests, [])
        self.assertEqual(handlers, [])
        self.assertEqual(contents, "")
        self.assertEqual(calls, [])

        token = "synthetic-read-token"

        def reject(request, timeout, _handlers):
            raise urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {}, io.BytesIO(token.encode()))

        exit_reason, contents, stdout, stderr, requests, _handlers = self._run_initial_budget_inline_step(
            token, reject
        )
        self.assertEqual(exit_reason, "Jobs API request failed")
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0][0].get_header("Authorization"), f"Bearer {token}")
        self.assertEqual(contents, "")
        self.assertIn("jobs_api_failure=http_error", stderr)
        self.assertNotIn(token, contents + stdout + stderr)

    def test_initial_budget_inline_step_rejects_identity_mismatch_without_fallback(self):
        def mismatched(request, timeout, _handlers):
            from datetime import datetime, timezone

            payload = {
                "total_count": 1,
                "jobs": [{
                    "id": 987654321,
                    "run_id": 50123456789,
                    "run_attempt": 2,
                    "name": "macos",
                    "workflow_name": "PikaDex CI",
                    "head_sha": "d" * 40,
                    "started_at": datetime.now(timezone.utc).isoformat(),
                }],
            }
            return json.dumps(payload).encode("utf-8")

        token = "synthetic-read-token"
        exit_reason, contents, stdout, stderr, requests, _handlers = self._run_initial_budget_inline_step(
            token, mismatched
        )
        self.assertEqual(exit_reason, "macos job identity mismatch")
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0][0].get_header("Authorization"), f"Bearer {token}")
        self.assertEqual(contents, "")
        self.assertNotIn(token, contents + stdout + stderr)

    def test_initial_budget_inline_step_rejects_redirect_before_following(self):
        token = "synthetic-read-token"

        def redirect(request, timeout, handlers):
            self.assertEqual(len(handlers), 1)
            handler = handlers[0]
            self.assertLess(handler.handler_order, urllib.request.HTTPRedirectHandler.handler_order)
            self.assertEqual(request.get_header("Authorization"), f"Bearer {token}")
            handler.http_error_302(
                request, io.BytesIO(), 302, "Found", {"Location": "https://attacker.invalid/jobs"}
            )
            self.fail("redirect handler returned instead of rejecting")

        exit_reason, contents, stdout, stderr, requests, handlers = self._run_initial_budget_inline_step(
            token, redirect
        )
        self.assertEqual(exit_reason, "Jobs API request failed")
        self.assertEqual(len(requests), 1)
        self.assertEqual(len(handlers), 1)
        self.assertIn("jobs_api_failure=redirect_rejected", stderr)
        self.assertNotIn("attacker.invalid", contents + stdout + stderr)
        self.assertNotIn(token, contents + stdout + stderr)

    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory(
            prefix="pikadex-ci-cache-runner-",
            dir="/private/tmp",
        )
        self.root = Path(self.temporary_directory.name) / "verification"
        self.environment = patch.dict(
            os.environ,
            {
                "PIKADEX_RELEASE_BUILD_ROOT": str(self.root),
                "PIKADEX_CACHE_FORCED": "false",
                "GITHUB_RUN_ID": "123456789",
                "GITHUB_RUN_ATTEMPT": "3",
                "GITHUB_WORKFLOW_REF": (
                    "danielbyon/PikaDex/.github/workflows/ci.yml@refs/heads/ci-catalog-cache-tests"
                ),
                "GITHUB_WORKFLOW_SHA": "a" * 40,
            },
            clear=False,
        )
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.addCleanup(self.temporary_directory.cleanup)
        self.runner = ci_verification.CICatalogVerificationRunner()

    def _initialize_with_stage_state(self):
        self.runner._initialize()
        self.runner.manifest["task"] = ci_verification.VERIFICATION_PURPOSE
        self.runner.manifest["workflowIdentity"] = self.runner._workflow_identity()
        self.runner.manifest["cacheVerification"] = {"stage": "prepare", "schemaVersion": 1}
        self.runner._write_manifest()
        self.runner._save_stage_state()

    def test_macro_validation_flag_is_limited_to_hosted_ci_builds(self):
        for runner_type, hosted, expected in (
            (release_verification.VerificationRunner, "false", False),
            (release_verification.VerificationRunner, "true", False),
            (ci_verification.CICatalogVerificationRunner, "false", False),
            (ci_verification.CICatalogVerificationRunner, "true", True),
        ):
            with self.subTest(runner=runner_type.__name__, hosted=hosted), patch.dict(os.environ, GITHUB_ACTIONS=hosted):
                runner = runner_type()
                pair = {"nativeSha256": "a" * 64, "descriptorSha256": "b" * 64}
                with patch.object(runner, "_reference_artifacts", return_value={"pair": pair}):
                    for action in ("build", "build-for-testing", "test", "test-without-building"):
                        args = runner._xcode_build_args("PokedexTests", "platform=iOS Simulator", action)
                        self.assertEqual(args.count("-skipMacroValidation"), int(expected))
                        self.assertNotIn("-skipPackagePluginValidation", args)
                        self.assertTrue(set(release_verification.XCODE_OFFLINE_FLAGS).issubset(args))
                with patch.object(runner, "_require_process", side_effect=RuntimeError("captured")) as process:
                    with self.assertRaisesRegex(RuntimeError, "captured"):
                        runner._package_provision(self.root / "log")
                args = process.call_args.args[0]
                self.assertEqual(args, [str(release_verification.PIPELINE_RUNNER), "prepare-tools"]
                                 + (["-skipMacroValidation"] if expected else []))

    def test_workflow_identity_records_workflow_definition_revision(self):
        identity = self.runner._workflow_identity()

        self.assertEqual(identity.get("workflowRef"), os.environ["GITHUB_WORKFLOW_REF"])
        self.assertEqual(identity.get("workflowSha"), os.environ["GITHUB_WORKFLOW_SHA"])

    def test_ci_workflow_keeps_legacy_event_sha_diagnostic(self):
        workflow_path = Path(__file__).resolve().parents[2] / ".github/workflows/ci.yml"
        workflow = workflow_path.read_text(encoding="utf-8")

        self.assertIn("printf 'workflow_sha=%s\\n' \"${GITHUB_SHA:-unknown}\"", workflow)
        self.assertIn("printf 'workflow_file_sha=%s\\n' \"${GITHUB_WORKFLOW_SHA:-unknown}\"", workflow)
        self.assertIn("printf 'workflow_ref=%s\\n' \"${GITHUB_WORKFLOW_REF:-unknown}\"", workflow)

    def test_ci_python_test_step_matches_the_local_preflight_inventory(self):
        workflow_path = Path(__file__).resolve().parents[2] / ".github/workflows/ci.yml"
        workflow = workflow_path.read_text(encoding="utf-8")
        step_start = workflow.index("      - name: Run release verifier Python tests")
        block_end = workflow.index("\n      - name:", step_start + 1)
        step = workflow[step_start:block_end]
        release_source = Path(release_verification.__file__).read_text(encoding="utf-8")
        runner_path = Path(release_verification.__file__).with_name("run_python_regression_tests.py")

        self.assertIn("id: python_tests", step)
        self.assertIn("run: python3 -m Scripts.run_python_regression_tests", step)
        self.assertIn('"Scripts.run_python_regression_tests"', release_source)
        self.assertIn("PIKADEX_PYTHON_TEST_STEP_OUTCOME: ${{ steps.python_tests.outcome }}", workflow)
        self.assertTrue(runner_path.is_file())
        self.assertIn("PYTHON_REGRESSION_TEST_MODULES", runner_path.read_text(encoding="utf-8"))

    def _mark_catalog_prerequisites_passed(self):
        for name in ci_verification.CATALOG_PREREQUISITE_GATES:
            self.runner.gates[name] = {
                "status": "passed",
                "startedAt": "2026-11-28T12:00:00+00:00",
                "finishedAt": "2026-11-28T12:00:01+00:00",
                "exitCode": 0,
                "failureKind": None,
            }

    def _toolchain_values(self):
        return {
            "xcode": "Xcode 27.2",
            "swift": "Swift 6.2",
            "pythonVersion": "3.14.0",
            "macOS": "27.0",
            "macOSBuild": "26A123",
            "macOSSDK": "27.0",
            "macOSSDKBuild": "26A123",
            "architecture": "arm64",
        }

    def _cache_fingerprint_for_generation(self, key, digest, generation):
        manifest_digest = generation["pipelineManifestSha256"]
        return {
            "key": key,
            "sha256": digest,
            "identity": {
                "pipelineManifestSha256": manifest_digest,
                "dependencies": [
                    {
                        "path": "Scripts/DataPipeline/pipeline-manifest.json",
                        "sha256": manifest_digest,
                    }
                ],
                "crawler": {"revision": generation["crawlerRevision"]},
            },
        }

    def _write_cache_candidate_reports(self, database_sha256, database_bytes, semantic_digest):
        report_root = self.runner.cache_candidate_output / "reports"
        report_root.mkdir(parents=True, exist_ok=True)
        (report_root / "preflight.json").write_text('{"passed":true}\n', encoding="utf-8")
        (report_root / "preflight.txt").write_text("preflight passed\n", encoding="utf-8")
        validation_path = report_root / "validation.json"
        validation_path.write_text(
            json.dumps(
                {
                    "databaseRole": "candidate",
                    "passed": True,
                    "semanticDigest": semantic_digest,
                },
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
        (report_root / "validation.txt").write_text("validation passed\n", encoding="utf-8")
        (report_root / "cache-candidate-validation.json").write_text(
            json.dumps(
                {
                    "schemaVersion": 1,
                    "status": "passed",
                    "databaseSha256": database_sha256,
                    "databaseBytes": database_bytes,
                    "semanticDigest": semantic_digest,
                    "validationReportSha256": release_verification.sha256_file(validation_path),
                    "validationReportBytes": validation_path.stat().st_size,
                },
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )

    def _write_matching_handoff_marker(self):
        handoff = {
            "schemaVersion": ci_verification.STAGE_HANDOFF_SCHEMA_VERSION,
            "task": ci_verification.VERIFICATION_PURPOSE,
            "workflow": self.runner._workflow_identity(),
        }
        (self.runner.evidence / "stage-handoff.json").write_text(
            json.dumps(handoff), encoding="utf-8"
        )

    def _write_legacy_candidate(self):
        self.runner.candidate.parent.mkdir(parents=True, exist_ok=True)
        self.runner.candidate.write_bytes(b"verified candidate")
        self.runner.provenance["candidateDatabase"] = {
            "sha256": release_verification.sha256_file(self.runner.candidate),
            "bytes": self.runner.candidate.stat().st_size,
        }

    def _accept_exact_cache_pair(self):
        self._write_legacy_candidate()
        self.runner.cache_decision = {
            "candidateValidation": {"status": "passed"},
            "generation": {"status": "not_run_exact_cache_hit"},
        }
        self.runner._cache_pair_output = self.runner.candidate.parent
        for name in ("PokemonReference.sqlite", "verification.json", "CatalogPair.json", "pair-validation.json"):
            artifact = self.runner._cache_pair_output / name
            if artifact.is_file():
                artifact.unlink()
        arguments = [
            str(release_verification.PIPELINE_RUNNER), "verify-pokemon-reference",
            "--legacy-database", str(self.runner.candidate),
            "--baseline-manifest", str(release_verification.REFERENCE_BASELINE),
            "--output-dir", str(self.runner.reference_output),
        ]
        self._write_reference_outputs(arguments, self.runner.evidence / "logs/reference.log", {})
        self.runner._cached_pair_descriptor_sha256 = release_verification.sha256_file(
            self.runner.reference_output / "CatalogPair.json"
        )

    def _mock_cached_pair_artifacts(self, descriptor_sha256):
        pair_output = self.runner.candidate.parent
        pair_output.mkdir(parents=True, exist_ok=True)
        (pair_output / "verification.json").write_text("{}")
        self.runner._cache_pair_output = pair_output
        return {"pair": {"generationID": "cache-validation-fixture", "descriptorSha256": descriptor_sha256}}

    def _write_reference_outputs(self, args, log, env):
        expected_args = [
            str(release_verification.PIPELINE_RUNNER), "verify-pokemon-reference",
            "--legacy-database", str(self.runner.candidate),
            "--baseline-manifest", str(release_verification.REFERENCE_BASELINE),
            "--output-dir", str(self.runner.reference_output),
        ]
        if "--native-database" in args:
            native_input = Path(args[args.index("--native-database") + 1])
            expected_args.extend(("--native-database", str(native_input)))
        else:
            native_input = None
        self.assertEqual(args, expected_args)
        output = self.runner.reference_output
        output.mkdir(exist_ok=True)
        native = output / "PokemonReference.sqlite"
        if native_input is not None:
            self.assertNotEqual(native_input, native)
            native.write_bytes(native_input.read_bytes())
            generation_id = "ci-reference-fixture-generation"
            with sqlite3.connect(native) as db:
                schema_hash = hashlib.sha256(
                    release_verification.native_schema(
                        db,
                        release_verification.load_baseline(release_verification.REFERENCE_BASELINE)["manifest"]["inputIdentitySHA256"],
                        generation_id,
                    )
                ).hexdigest()
        else:
            baseline = release_verification.load_baseline(release_verification.REFERENCE_BASELINE)
            frozen, original = baseline["manifest"], baseline["original"]
            generation_id = "ci-reference-fixture-generation"
            with sqlite3.connect(native) as db:
                create_reference_database(
                    db, frozen["inputIdentitySHA256"], version=3, generation_id=generation_id
                )
                schema_hash = hashlib.sha256(
                    release_verification.native_schema(db, frozen["inputIdentitySHA256"], generation_id)
                ).hexdigest()
        baseline = release_verification.load_baseline(release_verification.REFERENCE_BASELINE)
        frozen, original = baseline["manifest"], baseline["original"]
        db.close()
        legacy_model = {key: original[key] for key in ("modelFingerprint", "semanticDigest", "rowCounts", "schemaVersion")}
        report = {
            **release_verification.catalog_scope(), "passed": True,
            "native": {"sha256": release_verification.sha256_file(native), "bytes": native.stat().st_size,
                       "schemaFingerprint": schema_hash},
            "legacy": {**self.runner.provenance["candidateDatabase"], "expected": legacy_model,
                       "snapshotSchemaVersion": original["schemaVersion"],
                       **{key: original[key] for key in ("modelFingerprint", "semanticDigest", "rowCounts")}},
        }
        previous = report["originalProjection"] = {
            "projectionVersion": 1, "scope": ",".join(baseline["definition"]["families"]),
            "baselineManifestSHA256": release_verification.sha256_file(release_verification.REFERENCE_BASELINE),
            "exclusions": baseline["definition"]["exclusions"],
            "findings": {"legacy": {"changes": []}, "native": {"changes": []}},
            "typedReads": baseline["typedReads"],
        }
        report.update({key: frozen[key] for key in ("inputIdentitySHA256", "originalCommit", "crawlerRevision")})
        for side in ("legacy", "native"):
            count = sum(x["occurrences"] for x in baseline["findings"]["entries"] if side == "legacy" or x["scope"] == "projected")
            previous["findings"][side].update(expectedOccurrences=count, observedOccurrences=count)
            previous[side] = dict(differences=[], projection={
                level: frozen[level] for level in ("total", "byFamily", "byDataset", "byFamilyAndDataset")
            })
        previous["typedReadBinding"] = {
            "legacySHA256": report["legacy"]["sha256"], "nativeSHA256": report["native"]["sha256"],
            "valuesSHA256": hashlib.sha256(release_verification.reference_json_bytes(previous["typedReads"])).hexdigest(),
        }
        companion = release_verification.companion_path(release_verification.REFERENCE_BASELINE)
        moves = release_verification.load_move_baseline(companion, baseline)
        metrics = moves["manifest"]["metrics"]
        expanded = report["moveReference"] = {
            "scope": ",".join(moves["definition"]["families"]), "projectionVersion": 2,
            "baselineManifestSHA256": release_verification.sha256_file(companion),
            "expected": metrics, "findings": {}, "typedReads": moves["typedReads"],
        }
        for side in ("legacy", "native"):
            entries = [e for e in moves["findings"]["entries"] if side == "legacy" or e["scope"] == "projected"]
            count = sum(e["occurrences"] for e in entries)
            expanded["findings"][side] = {"scope": "fullLegacy" if side == "legacy" else "projected",
                                          "expectedOccurrences": count, "observedOccurrences": count,
                                          "observedEntries": entries, "changes": []}
            expanded[side] = {"projection": metrics, "differences": []}
        expanded["typedReadBinding"] = {
            "legacySHA256": report["legacy"]["sha256"], "nativeSHA256": report["native"]["sha256"],
            "valuesSHA256": hashlib.sha256(release_verification.reference_json_bytes(expanded["typedReads"])).hexdigest(),
            "baselineManifestSHA256": release_verification.sha256_file(companion),
        }
        coexistence = release_verification.load_coexistence_baseline(
            release_verification.coexistence_companion_path(release_verification.REFERENCE_BASELINE),
            baseline,
            moves,
        )
        coexistence_metrics = coexistence["manifest"]["metrics"]
        coexistence_entries = [
            entry for entry in coexistence["findings"]["entries"] if entry["scope"] == "projected"
        ]
        occurrence_count = sum(entry["occurrences"] for entry in coexistence_entries)
        catalog = report["catalogCoexistence"] = {
            "scope": ",".join(coexistence["definition"]["families"]),
            "projectionVersion": coexistence["manifest"]["projectionVersion"],
            "baselineManifestSHA256": release_verification.FROZEN_CATALOG_COEXISTENCE_MANIFEST,
            "expected": coexistence_metrics,
            "findings": {},
        }
        typed_readback = {
            field: None for field in release_verification.COEXISTENCE_TYPED_READBACK_FIELDS
        }
        typed_readback["game"] = "moon"
        catalog["typedReads"] = typed_readback
        catalog["typedReadBinding"] = {
            "legacySHA256": report["legacy"]["sha256"],
            "nativeSHA256": report["native"]["sha256"],
            "valuesSHA256": hashlib.sha256(
                release_verification.reference_json_bytes(typed_readback)
            ).hexdigest(),
        }
        for side in ("legacy", "native"):
            catalog[side] = {"projection": coexistence_metrics, "differences": []}
            catalog["findings"][side] = {
                "scope": "projected",
                "expectedOccurrences": occurrence_count,
                "observedOccurrences": occurrence_count,
                "observedEntries": coexistence_entries,
                "changes": [],
            }

        descriptor = reference_verification.catalog_pair_manifest(
            self.runner.candidate,
            native,
            generation_id,
            frozen["inputIdentitySHA256"],
        )
        descriptor_bytes = reference_verification.encode(descriptor)
        (output / reference_verification.PAIR_FILE_NAME).write_bytes(descriptor_bytes)
        report["catalogPair"] = {
            "generationID": generation_id,
            "inputIdentity": frozen["inputIdentitySHA256"],
            "descriptorSha256": hashlib.sha256(descriptor_bytes).hexdigest(),
        }
        report["pairValidationInputs"] = reference_verification.pair_validation_inputs(report)
        report_path = output / "verification.json"
        report_path.write_text(json.dumps(report, sort_keys=True))
        report_bytes = report_path.read_bytes()
        pair_validation = reference_verification.pair_validation_record(
            report, descriptor_bytes, report_bytes
        )
        (output / reference_verification.PAIR_VALIDATION_FILE_NAME).write_bytes(
            reference_verification.encode(pair_validation)
        )
        return 0

    def _reseal_pair_validation(self):
        output = self.runner.reference_output
        report_path = output / "verification.json"
        report_bytes = report_path.read_bytes()
        descriptor_bytes = (output / "CatalogPair.json").read_bytes()
        validation = reference_verification.pair_validation_record(
            json.loads(report_bytes), descriptor_bytes, report_bytes
        )
        (output / "pair-validation.json").write_bytes(reference_verification.encode(validation))

    def _rebind_mutated_native_artifact(self, receipt):
        output = self.runner.reference_output
        database = output / "PokemonReference.sqlite"
        report_path = output / "verification.json"
        report = json.loads(report_path.read_bytes())
        report["native"].update(
            sha256=release_verification.sha256_file(database),
            bytes=database.stat().st_size,
        )
        descriptor = reference_verification.catalog_pair_manifest(
            self.runner.candidate,
            database,
            report["catalogPair"]["generationID"],
            report["catalogPair"]["inputIdentity"],
        )
        descriptor_bytes = reference_verification.encode(descriptor)
        descriptor_path = output / "CatalogPair.json"
        descriptor_path.write_bytes(descriptor_bytes)
        report["catalogPair"]["descriptorSha256"] = hashlib.sha256(descriptor_bytes).hexdigest()
        report["pairValidationInputs"] = reference_verification.pair_validation_inputs(report)
        report_bytes = json.dumps(report, sort_keys=True).encode()
        report_path.write_bytes(report_bytes)
        validation_bytes = reference_verification.encode(
            reference_verification.pair_validation_record(report, descriptor_bytes, report_bytes)
        )
        validation_path = output / "pair-validation.json"
        validation_path.write_bytes(validation_bytes)

        retained_files = {
            receipt["retainedReport"]: report_bytes,
            receipt["retainedArtifacts"]["pairDescriptor"]: descriptor_bytes,
            receipt["retainedArtifacts"]["pairValidation"]: validation_bytes,
        }
        for relative, data in retained_files.items():
            (self.runner.evidence / relative).write_bytes(data)

        artifacts = receipt["artifacts"]
        artifacts["database"].update(sha256=report["native"]["sha256"], bytes=report["native"]["bytes"])
        for key, data in (("report", report_bytes), ("pairDescriptor", descriptor_bytes),
                          ("pairValidation", validation_bytes)):
            artifacts[key] = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
        artifacts["pair"].update(
            descriptorSha256=artifacts["pairDescriptor"]["sha256"],
            validationEvidenceSha256=artifacts["pairValidation"]["sha256"],
            nativeSha256=report["native"]["sha256"],
        )

    def _write_valid_stage_handoff(self):
        self._mark_catalog_prerequisites_passed()
        self.runner._save_stage_state()
        key = "pikadex-catalog-v1-" + "6" * 64
        self.runner.cache_fingerprint = {"key": key, "sha256": "6" * 64}
        self._write_legacy_candidate()
        digest = self.runner.provenance["candidateDatabase"]["sha256"]
        with patch.object(self.runner, "_run_process", side_effect=self._write_reference_outputs):
            self.runner._verify_pokemon_reference(self.runner.evidence / "logs/reference.log")
        first_stage_toolchain = self._toolchain_values()
        first_stage_toolchain["simulator"] = {"udid": "simulator-id"}
        self.runner.evidence.joinpath("toolchain.json").write_text(
            json.dumps(first_stage_toolchain), encoding="utf-8"
        )
        self.runner.initial_lock_sha = release_verification.sha256_file(
            release_verification.PACKAGE_LOCK
        )
        lock_snapshot = {
            "state": "file",
            "sha256": self.runner.initial_lock_sha,
            "bytes": release_verification.PACKAGE_LOCK.stat().st_size,
        }
        self.runner.initial_workspace_lock = lock_snapshot
        source_snapshot = {"Pokedex.sqlite": {"present": False}}
        self.runner.source_database_snapshot = source_snapshot
        self.runner.simulator_info = {"udid": "simulator-id"}
        self.runner.simulator_destination = "platform=iOS Simulator,name=iPhone 17,OS=27.0"
        log = self.runner.evidence / "logs" / "stage_handoff_write.log"
        with (
            patch.object(self.runner, "_snapshot_source_database", return_value=source_snapshot),
            patch.object(self.runner, "_repository_state", return_value={"head": "8" * 40}),
            patch.object(self.runner, "_lock_snapshot", return_value=lock_snapshot),
            patch.object(self.runner, "_require_candidate_closed", return_value=None),
        ):
            self.runner._write_stage_handoff(log)
        handoff = json.loads((self.runner.evidence / "stage-handoff.json").read_text())
        self.runner._save_stage_state()
        return log, key, digest, source_snapshot, lock_snapshot, handoff

    def test_load_recovers_running_gate_from_newer_manifest_as_interrupted(self):
        self._initialize_with_stage_state()
        self.runner.gates["catalog_verify"] = {
            "status": "running",
            "exitCode": None,
            "failureKind": None,
        }
        self.runner._write_manifest()

        next_stage = ci_verification.CICatalogVerificationRunner()
        next_stage._load_stage_state()

        self.assertEqual(next_stage.gates["catalog_verify"]["status"], "failed")
        self.assertEqual(next_stage.gates["catalog_verify"]["failureKind"], "runner_interrupted")
        self.assertEqual(next_stage.first_failure["gate"], "catalog_verify")

    def test_load_stage_state_rejects_another_workflow_attempt_and_symlinked_state(self):
        self._initialize_with_stage_state()
        manifest_path = self.runner.evidence / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["workflowIdentity"]["runAttempt"] = "99"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        with self.assertRaisesRegex(release_verification.VerificationError, "does not match this run"):
            ci_verification.CICatalogVerificationRunner()._load_stage_state()

        manifest["workflowIdentity"] = self.runner._workflow_identity()
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        self.runner.stage_state_path.unlink()
        outside = self.root / "state.json"
        outside.write_text("{}", encoding="utf-8")
        self.runner.stage_state_path.symlink_to(outside)
        with self.assertRaisesRegex(release_verification.VerificationError, "symbolic-link"):
            ci_verification.CICatalogVerificationRunner()._load_stage_state()

    def test_load_stage_state_rejects_changed_workflow_definition_identity(self):
        self._initialize_with_stage_state()

        for name, value in (
            ("GITHUB_WORKFLOW_SHA", "b" * 40),
            ("GITHUB_WORKFLOW_REF", "danielbyon/PikaDex/.github/workflows/ci.yml@refs/heads/other"),
        ):
            with self.subTest(name=name), patch.dict(os.environ, {name: value}):
                with self.assertRaisesRegex(
                    release_verification.VerificationError,
                    "does not match this run",
                ):
                    ci_verification.CICatalogVerificationRunner()._load_stage_state()

    def test_recovery_failure_preserves_existing_evidence_and_work(self):
        self.runner.root.mkdir(parents=True)
        self.runner.root_marker.write_text(
            "PikaDex A2 verification runner owns this directory.\n",
            encoding="utf-8",
        )
        self.runner.evidence.mkdir()
        self.runner.work.mkdir()
        retained_log = self.runner.evidence / "retained.log"
        retained_log.write_text("historical evidence\n", encoding="utf-8")
        retained_work = self.runner.work / "candidate.marker"
        retained_work.write_text("preserve\n", encoding="utf-8")

        with self.assertRaises(release_verification.VerificationError):
            self.runner._initialize_failure_evidence("manifest recovery failed")

        self.assertEqual(retained_log.read_text(encoding="utf-8"), "historical evidence\n")
        self.assertEqual(retained_work.read_text(encoding="utf-8"), "preserve\n")
        failure = json.loads((self.runner.evidence / "finalization-failure.json").read_text(encoding="utf-8"))
        self.assertIn("manifest recovery failed", failure["reason"])

    def test_catalog_handoff_failure_clears_cache_save_eligibility(self):
        self._initialize_with_stage_state()
        self.runner.cache_fingerprint = {"key": "pikadex-catalog-v1-" + "a" * 64, "sha256": "a" * 64}
        self.runner._save_stage_state()
        output_path = self.root / "catalog-output.txt"

        def mark_candidate_ready(_log):
            self.runner.cache_save_eligible = True
            self.runner.cache_decision = {"savePreparation": {"status": "ready"}}

        def fail_handoff(_log):
            raise release_verification.GateFailure("handoff rejected", 2, "candidate_binding")

        with (
            patch.dict(os.environ, {"GITHUB_OUTPUT": str(output_path)}),
            patch.object(self.runner, "_provision_crawler", new=lambda _log: None),
            patch.object(self.runner, "_package_provision", new=lambda _log: None),
            patch.object(self.runner, "_network_probe", new=lambda _log: None),
            patch.object(self.runner, "_catalog_verify", side_effect=mark_candidate_ready),
            patch.object(self.runner, "_verify_candidate_binding", new=lambda _log: None),
            patch.object(self.runner, "_write_stage_handoff", side_effect=fail_handoff),
        ):
            result = self.runner._catalog()

        self.assertEqual(result, 2, self.runner.first_failure)
        self.assertFalse(self.runner.cache_save_eligible)
        self.assertIn("cache_save_eligible=false", output_path.read_text(encoding="utf-8"))

    def test_finalizer_records_app_step_failure_even_with_valid_stage_state(self):
        self._initialize_with_stage_state()
        output_path = self.root / "finalizer-output.txt"

        outcomes = {
            "PIKADEX_VERIFICATION_ROOT_STEP_OUTCOME": "success",
            "PIKADEX_XCODE_STEP_OUTCOME": "success",
            "PIKADEX_PYTHON_TEST_STEP_OUTCOME": "success",
            "PIKADEX_PREPARE_STEP_OUTCOME": "success",
            "PIKADEX_CATALOG_STEP_OUTCOME": "success",
            "PIKADEX_APP_STEP_OUTCOME": "failure",
        }
        with (
            patch.dict(os.environ, {**outcomes, "GITHUB_OUTPUT": str(output_path)}),
            patch.object(self.runner, "_source_database_integrity", new=lambda _log: None),
            patch.object(self.runner, "_evidence_completeness", new=lambda _log: None),
        ):
            result = self.runner._finalize()

        manifest = json.loads((self.runner.evidence / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(result, 1)
        self.assertEqual(manifest["runState"], "failed")
        self.assertEqual(manifest["firstFailure"]["gate"], "app")
        self.assertEqual(manifest["workflowStepOutcomes"]["PIKADEX_APP_STEP_OUTCOME"], "failure")
        outputs = dict(line.split("=", 1) for line in output_path.read_text(encoding="utf-8").splitlines())
        self.assertEqual(outputs["terminal_run_state"], "failed")
        self.assertEqual(outputs["terminal_run_id"], self.runner._workflow_identity()["runId"])
        self.assertEqual(outputs["terminal_run_attempt"], self.runner._workflow_identity()["runAttempt"])
        self.assertEqual(outputs["terminal_workflow_ref"], self.runner._workflow_identity()["workflowRef"])
        self.assertEqual(outputs["terminal_workflow_sha"], self.runner._workflow_identity()["workflowSha"])

    def test_terminal_evidence_output_rejects_invalid_or_stale_persisted_state(self):
        self._initialize_with_stage_state()
        identity = self.runner._workflow_identity()
        output_path = self.root / "terminal-output.txt"
        terminal = {
            "task": ci_verification.VERIFICATION_PURPOSE,
            "workflowIdentity": identity,
            "runState": "failed",
            "firstFailure": {"gate": "app", "exitCode": 1},
            "finishedAt": "2026-12-18T10:00:00+00:00",
            "gates": {},
            "suites": {},
        }

        invalid_cases = {
            "in_progress": {**terminal, "runState": "in_progress"},
            "stale_run": {**terminal, "workflowIdentity": {**identity, "runId": "123456788"}},
            "malformed_finish_time": {**terminal, "finishedAt": "not-a-time"},
        }
        for name, manifest in invalid_cases.items():
            with self.subTest(name=name):
                output_path.write_text("", encoding="utf-8")
                self.runner.manifest = manifest
                state = {
                    "schemaVersion": ci_verification.STAGE_STATE_SCHEMA_VERSION,
                    "task": ci_verification.VERIFICATION_PURPOSE,
                    "runnerRoot": str(self.runner.root),
                    "workflow": identity,
                    "manifest": manifest,
                }
                (self.runner.evidence / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
                self.runner.stage_state_path.write_text(json.dumps(state), encoding="utf-8")
                with (
                    patch.dict(os.environ, {"GITHUB_OUTPUT": str(output_path)}),
                    self.assertRaises(release_verification.VerificationError),
                ):
                    self.runner._publish_terminal_evidence_output()
                self.assertEqual(output_path.read_text(encoding="utf-8"), "")

        output_path.write_text("", encoding="utf-8")
        self.runner.manifest = terminal
        (self.runner.evidence / "manifest.json").write_text(json.dumps(terminal), encoding="utf-8")
        self.runner.stage_state_path.write_text(
            json.dumps({
                "schemaVersion": ci_verification.STAGE_STATE_SCHEMA_VERSION,
                "task": ci_verification.VERIFICATION_PURPOSE,
                "runnerRoot": str(self.runner.root),
                "workflow": identity,
                "manifest": {**terminal, "runState": "in_progress"},
            }),
            encoding="utf-8",
        )
        with (
            patch.dict(os.environ, {"GITHUB_OUTPUT": str(output_path)}),
            self.assertRaises(release_verification.VerificationError),
        ):
            self.runner._publish_terminal_evidence_output()
        self.assertEqual(output_path.read_text(encoding="utf-8"), "")

        output_path.write_text("", encoding="utf-8")
        (self.runner.evidence / "manifest.json").write_text("{", encoding="utf-8")
        with (
            patch.dict(os.environ, {"GITHUB_OUTPUT": str(output_path)}),
            self.assertRaises(release_verification.VerificationError),
        ):
            self.runner._publish_terminal_evidence_output()
        self.assertEqual(output_path.read_text(encoding="utf-8"), "")

    def test_terminal_evidence_output_accepts_matching_passed_manifest(self):
        self._initialize_with_stage_state()
        identity = self.runner._workflow_identity()
        output_path = self.root / "terminal-output.txt"
        manifest = {
            "task": ci_verification.VERIFICATION_PURPOSE,
            "workflowIdentity": identity,
            "runState": "passed",
            "firstFailure": None,
            "finishedAt": "2026-12-18T10:00:00+00:00",
            "gates": {},
            "suites": {},
        }
        self.runner.manifest = manifest
        state = {
            "schemaVersion": ci_verification.STAGE_STATE_SCHEMA_VERSION,
            "task": ci_verification.VERIFICATION_PURPOSE,
            "runnerRoot": str(self.runner.root),
            "workflow": identity,
            "manifest": manifest,
        }
        (self.runner.evidence / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        self.runner.stage_state_path.write_text(json.dumps(state), encoding="utf-8")

        with patch.dict(os.environ, {"GITHUB_OUTPUT": str(output_path)}):
            self.runner._publish_terminal_evidence_output()

        outputs = dict(line.split("=", 1) for line in output_path.read_text(encoding="utf-8").splitlines())
        self.assertEqual(outputs["terminal_run_state"], "passed")
        self.assertEqual(outputs["terminal_run_id"], identity["runId"])

    def test_finalizer_does_not_publish_upload_eligibility_before_stage_state_persists(self):
        self._initialize_with_stage_state()
        output_path = self.root / "interrupted-finalizer-output.txt"
        outcomes = {
            f"PIKADEX_{step}_STEP_OUTCOME": "success"
            for step in ("VERIFICATION_ROOT", "XCODE", "PYTHON_TEST", "PREPARE", "CATALOG", "APP", "SIMULATOR_CLEANUP")
        }
        save_stage_state = self.runner._save_stage_state

        def interrupt_after_terminal_manifest_write():
            if self.runner.manifest.get("finishedAt"):
                raise OSError("simulated interruption")
            save_stage_state()

        with (
            patch.dict(os.environ, {**outcomes, "GITHUB_OUTPUT": str(output_path)}),
            patch.object(self.runner, "_source_database_integrity", return_value=None),
            patch.object(self.runner, "_evidence_completeness", return_value=None),
            patch.object(self.runner, "_save_stage_state", side_effect=interrupt_after_terminal_manifest_write),
            self.assertRaises(OSError),
        ):
            self.runner._finalize()
        self.assertFalse(output_path.exists())
        manifest = json.loads((self.runner.evidence / "manifest.json").read_text(encoding="utf-8"))
        state = json.loads(self.runner.stage_state_path.read_text(encoding="utf-8"))
        self.assertIn(manifest["runState"], {"passed", "failed"})
        self.assertNotEqual(state["manifest"], manifest)

    def test_supervisor_cli_failure_reaches_existing_finalizer_step_outcome(self):
        from contextlib import redirect_stderr
        from datetime import datetime, timezone
        from io import StringIO
        import time

        self._initialize_with_stage_state()
        real_supervise = workload_deadline.supervise_processes
        real_members = workload_deadline.active_process_group_members
        lookup_failed = False

        def fail_first_owned_lookup(group_id):
            nonlocal lookup_failed
            if not lookup_failed:
                lookup_failed = True
                raise workload_deadline.ProcessGroupLookupFailure("timeout")
            return real_members(group_id)

        def supervise_fixture_children(_verifier_command, _observer_factory, deadline, **kwargs):
            return real_supervise(
                [sys.executable, "-c", "pass"],
                lambda _pid: [sys.executable, "-c", "pass"],
                deadline,
                terminate_grace_seconds=0.05,
                poll_seconds=0.01,
                completion_record=kwargs.get("completion_record"),
                completion_binding=kwargs.get("completion_binding"),
            )

        started_at = datetime.now(timezone.utc).isoformat()
        identity = {"run_id": "123456789", "run_attempt": "3", "head_sha": "a" * 40}
        diagnostic = StringIO()
        with (
            patch.dict(os.environ, {
                "RUNNER_TEMP": self.temporary_directory.name,
                "PIKADEX_APP_STEP_DEADLINE_MONOTONIC": str(time.monotonic() + 600),
            }),
            patch.object(
                workload_deadline,
                "job_context_from_environment",
                return_value=(identity, {"started_at": started_at}),
            ),
            patch.object(workload_deadline, "supervise_processes", side_effect=supervise_fixture_children),
            patch.object(
                workload_deadline,
                "active_process_group_members",
                side_effect=fail_first_owned_lookup,
            ),
            patch.object(sys, "argv", ["workload_deadline.py", "--supervise-app"]),
            redirect_stderr(diagnostic),
        ):
            app_exit_code = workload_deadline.main()

        self.assertTrue(lookup_failed)
        self.assertEqual(app_exit_code, 2)
        self.assertIn("process-group lookup timeout", diagnostic.getvalue())

        app_step_outcome = "success" if app_exit_code == 0 else "failure"
        outcomes = {
            "PIKADEX_VERIFICATION_ROOT_STEP_OUTCOME": "success",
            "PIKADEX_XCODE_STEP_OUTCOME": "success",
            "PIKADEX_PYTHON_TEST_STEP_OUTCOME": "success",
            "PIKADEX_PREPARE_STEP_OUTCOME": "success",
            "PIKADEX_CATALOG_STEP_OUTCOME": "success",
            "PIKADEX_APP_STEP_OUTCOME": app_step_outcome,
        }
        with (
            patch.dict(os.environ, outcomes),
            patch.object(self.runner, "_source_database_integrity", new=lambda _log: None),
            patch.object(self.runner, "_evidence_completeness", new=lambda _log: None),
        ):
            finalizer_exit_code = self.runner._finalize()

        manifest = json.loads((self.runner.evidence / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(finalizer_exit_code, 1)
        self.assertEqual(manifest["runState"], "failed")
        self.assertEqual(manifest["firstFailure"]["gate"], "app")
        self.assertEqual(manifest["workflowStepOutcomes"]["PIKADEX_APP_STEP_OUTCOME"], app_step_outcome)

    def test_finalizer_does_not_pass_cancelled_or_skipped_app_stages(self):
        for app_outcome in ("cancelled", "skipped"):
            with self.subTest(outcome=app_outcome):
                root = Path(self.temporary_directory.name) / f"verification-{app_outcome}"
                with patch.dict(os.environ, {"PIKADEX_RELEASE_BUILD_ROOT": str(root)}):
                    runner = ci_verification.CICatalogVerificationRunner()
                    runner._initialize()
                    runner.manifest["task"] = ci_verification.VERIFICATION_PURPOSE
                    runner.manifest["workflowIdentity"] = runner._workflow_identity()
                    runner.manifest["cacheVerification"] = {
                        "stage": "prepare",
                        "schemaVersion": ci_verification.STAGE_STATE_SCHEMA_VERSION,
                    }
                    runner._write_manifest()
                    runner._save_stage_state()

                outcomes = {
                    "PIKADEX_VERIFICATION_ROOT_STEP_OUTCOME": "success",
                    "PIKADEX_XCODE_STEP_OUTCOME": "success",
                    "PIKADEX_PYTHON_TEST_STEP_OUTCOME": "success",
                    "PIKADEX_PREPARE_STEP_OUTCOME": "success",
                    "PIKADEX_CATALOG_STEP_OUTCOME": "success",
                    "PIKADEX_APP_STEP_OUTCOME": app_outcome,
                }
                with (
                    patch.dict(os.environ, outcomes),
                    patch.object(runner, "_source_database_integrity", new=lambda _log: None),
                    patch.object(runner, "_evidence_completeness", new=lambda _log: None),
                ):
                    result = runner._finalize()

                manifest = json.loads((runner.evidence / "manifest.json").read_text(encoding="utf-8"))
                self.assertEqual(result, 1)
                self.assertEqual(manifest["runState"], "failed")
                self.assertEqual(manifest["firstFailure"]["gate"], "app")
                self.assertEqual(
                    manifest["workflowStepOutcomes"]["PIKADEX_APP_STEP_OUTCOME"],
                    app_outcome,
                )

    def test_workflow_claims_verification_root_before_host_preflight(self):
        workflow = (Path(__file__).resolve().parents[2] / ".github/workflows/ci.yml").read_text(
            encoding="utf-8"
        )
        marker_step = workflow.index("- name: Establish release verifier ownership marker")
        xcode_step = workflow.index("- name: Verify Xcode 27.2")
        python_step = workflow.index("- name: Run release verifier Python tests")

        self.assertLess(marker_step, xcode_step)
        self.assertLess(marker_step, python_step)
        self.assertIn("Refusing to claim a nonempty unowned verification root", workflow)

    def test_finalizer_preserves_existing_logs_when_both_stage_recovery_sources_are_invalid(self):
        self._initialize_with_stage_state()
        retained = self.runner.evidence / "logs" / "catalog_verify.log"
        retained.write_text("keep this log\n", encoding="utf-8")
        self.runner.stage_state_path.write_text("{", encoding="utf-8")
        (self.runner.evidence / "provenance.json").write_text("{", encoding="utf-8")

        result = self.runner._finalize()

        self.assertEqual(result, 2)
        self.assertEqual(retained.read_text(encoding="utf-8"), "keep this log\n")
        failure = json.loads((self.runner.evidence / "finalization-failure.json").read_text())
        self.assertIn("could not recover evidence", failure["reason"].lower())

    def test_finalizer_records_earliest_workflow_failure_without_stage_evidence(self):
        outcomes = {
            "PIKADEX_VERIFICATION_ROOT_STEP_OUTCOME": "success",
            "PIKADEX_XCODE_STEP_OUTCOME": "failure",
            "PIKADEX_PYTHON_TEST_STEP_OUTCOME": "skipped",
            "PIKADEX_PREPARE_STEP_OUTCOME": "skipped",
            "PIKADEX_CATALOG_STEP_OUTCOME": "skipped",
            "PIKADEX_APP_STEP_OUTCOME": "skipped",
        }

        with (
            patch.dict(os.environ, outcomes),
            patch.object(self.runner, "_source_database_integrity", new=lambda _log: None),
            patch.object(self.runner, "_evidence_completeness", new=lambda _log: None),
        ):
            result = self.runner._finalize()

        manifest = json.loads((self.runner.evidence / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["firstFailure"]["gate"], "xcode")
        self.assertEqual(manifest["firstFailure"]["failureKind"], "pre_verification_failure")
        self.assertEqual(result, 1)
        self.assertEqual(manifest["gates"]["catalog_fingerprint"]["status"], "not_run")
        self.assertEqual(manifest["gates"]["catalog_verify"]["status"], "not_run")

    def test_load_stage_state_rejects_malformed_first_failure_record(self):
        self._initialize_with_stage_state()
        state = json.loads(self.runner.stage_state_path.read_text(encoding="utf-8"))
        state["firstFailure"] = "invalid failure record"
        self.runner.stage_state_path.write_text(json.dumps(state), encoding="utf-8")

        with self.assertRaisesRegex(release_verification.VerificationError, "invalid first failure"):
            ci_verification.CICatalogVerificationRunner()._load_stage_state()

    def test_load_stage_state_rejects_falsey_malformed_first_failure_record(self):
        self._initialize_with_stage_state()
        state = json.loads(self.runner.stage_state_path.read_text(encoding="utf-8"))
        state["firstFailure"] = []
        self.runner.stage_state_path.write_text(json.dumps(state), encoding="utf-8")

        with self.assertRaisesRegex(release_verification.VerificationError, "invalid first failure"):
            ci_verification.CICatalogVerificationRunner()._load_stage_state()

    def test_existing_evidence_rejects_malformed_first_failure_record(self):
        self._initialize_with_stage_state()
        manifest_path = self.runner.evidence / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["firstFailure"] = "invalid failure record"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        with self.assertRaisesRegex(release_verification.VerificationError, "invalid first failure record"):
            self.runner._restore_from_existing_evidence()

    def test_prepare_initializes_evidence_and_runs_preflight_before_fingerprint(self):
        calls = []

        def gate(name, action):
            calls.append(name)
            self.runner.gates[name]["status"] = "running"
            action(self.runner.evidence / "logs" / f"{name}.log")
            self.runner.gates[name]["status"] = "passed"
            return True

        with (
            patch.object(self.runner, "_gate", side_effect=gate),
            patch.object(self.runner, "_preflight", return_value=None),
            patch.object(self.runner, "_capture_toolchain", return_value=None),
            patch.object(self.runner, "_capture_catalog_fingerprint", return_value=None),
        ):
            result = self.runner._prepare()

        self.assertEqual(result, 0)
        self.assertEqual(calls, ["preflight", "toolchain_capture", "catalog_fingerprint"])
        manifest = json.loads((self.runner.evidence / "manifest.json").read_text())
        self.assertEqual(manifest["cacheVerification"]["stage"], "prepare")
        self.assertTrue(self.runner.stage_state_path.is_file())

    def test_stage_error_records_first_failure_and_initialization_state(self):
        self._initialize_with_stage_state()
        self.runner.first_failure = None

        self.runner._record_stage_error("prepare", OSError(28, "No space left on device"))

        self.assertEqual(self.runner.first_failure["failureKind"], "disk_exhaustion")
        self.assertEqual(self.runner.first_failure["exitCode"], 28)
        self.assertEqual(self.runner.manifest["initializationState"], "failed")

    def test_capture_cache_restore_records_exact_observation_and_bypass(self):
        self._initialize_with_stage_state()
        key = "pikadex-catalog-v1-" + "b" * 64
        self.runner.cache_fingerprint = {"key": key, "sha256": "b" * 64}
        log = self.runner.evidence / "logs" / "catalog_verify.log"

        with patch.dict(
            os.environ,
            {
                "PIKADEX_CACHE_RESTORE_OUTCOME": "success",
                "PIKADEX_CACHE_RESTORE_HIT": "true",
                "PIKADEX_CACHE_PRIMARY_KEY": key,
                "PIKADEX_CACHE_MATCHED_KEY": key,
                "PIKADEX_CACHE_FORCED": "false",
            },
        ):
            self.runner._capture_cache_restore(log)

        self.assertEqual(self.runner.cache_restore["status"], "exact_hit")
        self.assertTrue(self.runner.cache_restore["accepted"])
        self.assertEqual(
            json.loads((self.runner.evidence / "cache-restore-observation.json").read_text())["expectedKey"],
            key,
        )

        with patch.dict(os.environ, {"PIKADEX_CACHE_FORCED": "true"}):
            self.runner._capture_cache_restore(log)
        self.assertEqual(self.runner.cache_restore["status"], "bypassed")
        self.assertTrue(self.runner.cache_decision["forcedUncached"])

    def test_capture_catalog_fingerprint_records_key_before_external_provisioning(self):
        self._initialize_with_stage_state()
        toolchain = self.runner.evidence / "toolchain.json"
        toolchain.write_text(
            json.dumps(self._toolchain_values()),
            encoding="utf-8",
        )
        key = "pikadex-catalog-v1-" + "c" * 64
        payload = release_verification.REPOSITORY_ROOT / "build" / "ci-catalog-cache" / "payload"
        output = self.root / "github-output.txt"
        log = self.runner.evidence / "logs" / "catalog_fingerprint.log"

        with (
            patch.object(
                ci_verification.catalog_cache,
                "build_catalog_fingerprint",
                return_value={"key": key, "sha256": "c" * 64, "identity": {"scalars": {}}},
            ),
            patch.object(ci_verification.catalog_cache, "prepare_cache_staging", return_value=payload),
            patch.dict(os.environ, {"GITHUB_OUTPUT": str(output)}),
        ):
            self.runner._capture_catalog_fingerprint(log)

        self.assertEqual(self.runner.cache_fingerprint["key"], key)
        self.assertIn(f"key={key}", output.read_text(encoding="utf-8"))
        self.assertEqual(
            self.runner.cache_fingerprint["cachePayloadRelativePath"],
            "build/ci-catalog-cache/payload",
        )
        self.assertTrue(self.runner.cache_fingerprint["cacheUsable"])

    def test_forced_fingerprint_skips_local_cache_staging(self):
        self._initialize_with_stage_state()
        (self.runner.evidence / "toolchain.json").write_text(
            json.dumps(self._toolchain_values()),
            encoding="utf-8",
        )
        output = self.root / "github-output.txt"
        log = self.runner.evidence / "logs" / "catalog_fingerprint.log"
        with (
            patch.object(
                ci_verification.catalog_cache,
                "build_catalog_fingerprint",
                return_value={"key": "pikadex-catalog-v1-" + "c" * 64, "sha256": "c" * 64, "identity": {}},
            ),
            patch.object(ci_verification.catalog_cache, "prepare_cache_staging") as prepare,
            patch.dict(os.environ, {"PIKADEX_CACHE_FORCED": "true", "GITHUB_OUTPUT": str(output)}),
        ):
            self.runner._capture_catalog_fingerprint(log)

        prepare.assert_not_called()
        self.assertFalse(self.runner.cache_fingerprint["cacheUsable"])
        self.assertEqual(self.runner.cache_fingerprint["cacheStaging"]["status"], "bypassed")
        self.assertIn("cache_usable=false", output.read_text(encoding="utf-8"))

    def test_cache_staging_failure_keeps_fingerprint_available_for_uncached_generation(self):
        self._initialize_with_stage_state()
        (self.runner.evidence / "toolchain.json").write_text(
            json.dumps(self._toolchain_values()),
            encoding="utf-8",
        )
        output = self.root / "github-output.txt"
        log = self.runner.evidence / "logs" / "catalog_fingerprint.log"
        with (
            patch.object(
                ci_verification.catalog_cache,
                "build_catalog_fingerprint",
                return_value={"key": "pikadex-catalog-v1-" + "d" * 64, "sha256": "d" * 64, "identity": {}},
            ),
            patch.object(
                ci_verification.catalog_cache,
                "prepare_cache_staging",
                side_effect=ci_verification.catalog_cache.CacheStagingUnavailable("cache root is read-only"),
            ),
            patch.dict(os.environ, {"GITHUB_OUTPUT": str(output)}),
        ):
            self.runner._capture_catalog_fingerprint(log)

        self.assertIsNotNone(self.runner.cache_fingerprint)
        self.assertFalse(self.runner.cache_fingerprint["cacheUsable"])
        self.assertEqual(self.runner.cache_fingerprint["cacheStaging"]["status"], "unavailable")
        self.assertIn("key=pikadex-catalog-v1-", output.read_text(encoding="utf-8"))
        self.assertIn("cache_usable=false", output.read_text(encoding="utf-8"))

    def test_exact_cache_hit_skips_generation_after_fresh_candidate_validation(self):
        self._initialize_with_stage_state()
        key = "pikadex-catalog-v1-" + "d" * 64
        self.runner.cache_fingerprint = {"key": key, "sha256": "d" * 64}
        log = self.runner.evidence / "logs" / "catalog_verify.log"

        def observe_restore(_log):
            self.runner.cache_restore = {
                "accepted": True,
                "cacheHit": "true",
                "matchedKey": key,
                "expectedKey": key,
                "forced": False,
            }
            self.runner.cache_decision = {"candidateValidation": {"status": "not_run"}}

        def validate_candidate(_log):
            self._accept_exact_cache_pair()

        with (
            patch.object(self.runner, "_capture_cache_restore", side_effect=observe_restore),
            patch.object(self.runner, "_validate_exact_cache_candidate", side_effect=validate_candidate),
            patch.object(release_verification.VerificationRunner, "_select_legacy_catalog") as generate,
            patch.object(self.runner, "_run_process", side_effect=self._write_reference_outputs) as native,
        ):
            self.runner._catalog_verify(log)

        generate.assert_not_called()
        native.assert_called_once()
        self.assertEqual(self.runner.cache_decision["pokemonReference"]["status"], "passed")
        self.assertFalse(self.runner.cache_save_eligible)
        self.assertEqual(self.runner.cache_decision["generation"]["status"], "not_run_exact_cache_hit")

    def test_native_failure_is_terminal_after_either_legacy_selection(self):
        self._initialize_with_stage_state()
        self.runner.cache_fingerprint = {"key": "pikadex-catalog-v1-" + "c" * 64}
        log = self.runner.evidence / "logs" / "reference-failure.log"

        def reject_native(args, _log, _env):
            self.assertEqual(args[1], "verify-pokemon-reference")
            self.runner.reference_output.mkdir()
            diagnostics = self.runner.reference_output / "diagnostics"
            diagnostics.mkdir()
            stages = diagnostics / "stages"
            stages.mkdir()
            coexistence_readback = stages / "coexistence-typed-reads.json"
            coexistence_readback.write_text('{"locations":[]}', encoding="utf-8")
            stage_log = "verify-native-reference.log" if "--native-database" in args else "generate-native-reference.log"
            (diagnostics / stage_log).write_text("typed read failed")
            (self.runner.reference_output / "verification.json").write_text('{"passed":false,"error":"projection mismatch"}')
            return 5

        def accept_cache(_log):
            self._accept_exact_cache_pair()

        for warm in (True, False):
            with self.subTest(warm=warm):
                self.runner.cache_restore = {"accepted": warm, "cacheHit": str(warm).lower(), "expectedKey": "exact"}
                self.runner.cache_decision = {}
                with (
                    patch.object(self.runner, "_capture_cache_restore"),
                    patch.object(self.runner, "_validate_exact_cache_candidate", side_effect=accept_cache),
                    patch.object(ci_verification.catalog_cache, "clear_partial_cache_payload"),
                    patch.object(release_verification.VerificationRunner, "_select_legacy_catalog",
                                 side_effect=lambda _log: self._write_legacy_candidate()) as generate,
                    patch.object(self.runner, "_run_process", side_effect=reject_native) as native,
                    patch.object(self.runner, "_prepare_cache_save") as save,
                    self.assertRaises(release_verification.GateFailure) as raised,
                ):
                    self.runner._catalog_verify(log)
                self.assertEqual(raised.exception.exit_code, 5)
                self.assertEqual(generate.call_count, int(not warm))
                native.assert_called_once()
                save.assert_not_called()
                self.assertFalse(self.runner.cache_save_eligible)
                self.assertFalse((self.runner.evidence / "stage-handoff.json").exists())
                self.assertEqual(self.runner.cache_decision["pokemonReference"]["status"], "failed")
                retained = self.runner.evidence / "reports/pokemon-reference/verification.json"
                self.assertEqual(json.loads(retained.read_bytes())["error"], "projection mismatch")
                stage_log = "verify-native-reference.log" if warm else "generate-native-reference.log"
                diagnostic = Path("diagnostics") / stage_log
                self.assertEqual((retained.parent / diagnostic).read_text(), "typed read failed")
                coexistence_diagnostic = Path("diagnostics/stages/coexistence-typed-reads.json")
                retained_readback = retained.parent / coexistence_diagnostic
                self.assertEqual(retained_readback.read_text(), '{"locations":[]}')
                retained_readback.unlink()
                (retained.parent / diagnostic).unlink()
                (self.runner.reference_output / diagnostic).unlink()
                (self.runner.reference_output / coexistence_diagnostic).unlink()
                (self.runner.reference_output / coexistence_diagnostic.parent).rmdir()
                (self.runner.reference_output / diagnostic.parent).rmdir()
                retained.unlink()
                (self.runner.reference_output / "verification.json").unlink()
                self.runner.reference_output.rmdir()

    def test_false_move_receipts_block_cache_save_on_both_legacy_paths(self):
        self._initialize_with_stage_state()
        self.runner.cache_fingerprint = {"key": "exact"}
        log = self.runner.evidence / "logs/reference.log"

        def select_cache(_log):
            self._accept_exact_cache_pair()

        def false_receipt(args, log, env):
            self._write_reference_outputs(args, log, env)
            report = self.runner.reference_output / "verification.json"
            result = json.loads(report.read_bytes())
            move = result["moveReference"]
            if mutation == "self-reported metrics":
                for metrics in (move["expected"], move["legacy"]["projection"], move["native"]["projection"]):
                    metrics["total"]["records"]["sha256"] = "1" * 64
            elif mutation == "missing finding":
                move["findings"]["native"]["observedEntries"].pop()
            else:
                move["typedReads"]["fireRedPikachuLevel"].reverse()
                move["typedReadBinding"]["valuesSHA256"] = hashlib.sha256(
                    release_verification.reference_json_bytes(move["typedReads"])).hexdigest()
            report.write_text(json.dumps(result))
            self._reseal_pair_validation()
            return 0

        for warm in (True, False):
            for mutation in ("self-reported metrics", "missing finding", "rehashed typed read"):
                with self.subTest(warm=warm, mutation=mutation):
                    self.runner.cache_decision = {}
                    self.runner.cache_restore = {"accepted": warm, "cacheHit": str(warm).lower(), "expectedKey": "exact"}
                    with (
                        patch.object(self.runner, "_capture_cache_restore"),
                        patch.object(self.runner, "_validate_exact_cache_candidate", side_effect=select_cache),
                        patch.object(ci_verification.catalog_cache, "clear_partial_cache_payload"),
                        patch.object(release_verification.VerificationRunner, "_select_legacy_catalog",
                                     side_effect=lambda _: self._write_legacy_candidate()) as generate,
                        patch.object(self.runner, "_require_database_closed"),
                        patch.object(self.runner, "_run_process", side_effect=false_receipt),
                        patch.object(self.runner, "_prepare_cache_save") as save,
                        self.assertRaises(release_verification.GateFailure),
                    ):
                        self.runner._catalog_verify(log)
                    self.assertEqual(generate.call_count, int(not warm))
                    save.assert_not_called()
                    self.assertFalse(self.runner.cache_save_eligible)
                    self.assertEqual(self.runner.cache_decision["pokemonReference"]["status"], "failed")
                    self.assertNotIn("pokemonReference", self.runner.provenance)
                    self.assertFalse((self.runner.evidence / "stage-handoff.json").exists())
                    retained = self.runner.evidence / "reports/pokemon-reference/verification.json"
                    self.assertTrue(json.loads(retained.read_bytes())["passed"])
                    retained.unlink()
                    for artifact in self.runner.reference_output.iterdir():
                        artifact.unlink()
                    self.runner.reference_output.rmdir()

    def test_reference_report_must_identify_both_actual_files_and_the_frozen_baseline(self):
        self._initialize_with_stage_state()
        self._write_legacy_candidate()
        for key in ("native", "legacy", "scope", "baselineManifestSHA256", "passed", "typedReads", "typedReadBinding", "findings", "changedTypedValue"):
            with self.subTest(field=key):
                def substitute_identity(args, log, env):
                    self._write_reference_outputs(args, log, env)
                    path = self.runner.reference_output / "verification.json"
                    data = json.loads(path.read_bytes())
                    if key == "changedTypedValue":
                        data["originalProjection"]["typedReads"]["rotom"] = [{"ordinal": 99}]
                    elif key in ("typedReads", "typedReadBinding", "findings"):
                        data["originalProjection"][key] = None
                    else:
                        data[key] = None
                    path.write_text(json.dumps(data))
                    return 0

                with patch.object(self.runner, "_run_process", side_effect=substitute_identity):
                    with self.assertRaises(release_verification.GateFailure):
                        self.runner._verify_pokemon_reference(self.runner.evidence / "logs/reference.log")
                self.assertNotIn("pokemonReference", self.runner.provenance)
                (self.runner.evidence / "reports/pokemon-reference/verification.json").unlink()
                for path in self.runner.reference_output.iterdir():
                    path.unlink()
                self.runner.reference_output.rmdir()

    def test_report_omissions_and_rehashed_incomplete_typed_values_block_handoff(self):
        self._initialize_with_stage_state()
        self._write_legacy_candidate()
        log = self.runner.evidence / "logs/reference.log"
        report_path = self.runner.reference_output / "verification.json"
        self._write_reference_outputs([
            str(release_verification.PIPELINE_RUNNER), "verify-pokemon-reference", "--legacy-database", str(self.runner.candidate),
            "--baseline-manifest", str(release_verification.REFERENCE_BASELINE), "--output-dir", str(self.runner.reference_output),
        ], log, {})
        original = report_path.read_bytes()
        self.assertEqual(json.loads(original)["originalProjection"]["typedReads"]["swordForecast"], [])
        for path in self.runner.reference_output.iterdir():
            path.unlink()
        self.runner.reference_output.rmdir()
        cases = [
            ("originalProjection", side, "projection", scope) for side in ("legacy", "native") for scope in ("total", "byFamily", "byDataset", "byFamilyAndDataset")
        ] + [
            ("originalProjection", "legacy", "projection", "byFamilyAndDataset", "pokemon"),
            ("originalProjection", "native", "projection", "byDataset", "scarlet"),
            ("native", "schemaFingerprint"), ("legacy", "modelFingerprint"), ("legacy", "snapshotSchemaVersion"),
            ("legacy", "rowCounts"), ("legacy", "expected"), ("projectionVersion",), ("exclusions",),
            ("originalProjection", "findings", "native", "observedOccurrences"), ("originalProjection", "typedReadBinding", "valuesSHA256"),
            ("originalProjection", "scope"), ("originalProjection", "exclusions"), ("originalProjection", "baselineManifestSHA256"),
            ("originalProjection", "projectionVersion"), ("moveReference", "scope"), ("productionCatalog",), ("nativeArtifactClassification",),
            ("moveReference",), ("moveReference", "expected"), ("moveReference", "projectionVersion"),
            ("moveReference", "findings", "legacy", "observedEntries"),
            ("moveReference", "findings", "native", "observedEntries"),
            ("moveReference", "native", "projection", "byFamily", "learnsets"),
            ("moveReference", "legacy", "projection", "byFamilyAndDataset", "evolutions", "national"),
            ("moveReference", "typedReadBinding", "legacySHA256"), ("moveReference", "typedReadBinding", "nativeSHA256"),
            ("moveReference", "typedReadBinding", "baselineManifestSHA256"),
        ] + [("originalProjection", "typedReads", key) for key in json.loads(original)["originalProjection"]["typedReads"]]
        for fields in cases:
            with self.subTest(fields=fields):
                def omit_field(args, log, env):
                    self._write_reference_outputs(args, log, env)
                    data = json.loads(original)
                    target = data
                    for field in fields[:-1]:
                        target = target[field]
                    del target[fields[-1]]
                    if fields[:2] == ("originalProjection", "typedReads"):
                        data["originalProjection"]["typedReadBinding"]["valuesSHA256"] = hashlib.sha256(
                            release_verification.reference_json_bytes(data["originalProjection"]["typedReads"])
                        ).hexdigest()
                    report_path.write_text(json.dumps(data))
                    self._reseal_pair_validation()
                    return 0

                with (
                    patch.object(self.runner, "_require_database_closed"),
                    patch.object(self.runner, "_require_candidate_closed"),
                    patch.object(self.runner, "_run_process", side_effect=omit_field),
                    self.assertRaises(release_verification.GateFailure),
                ):
                    self.runner._verify_pokemon_reference(log)
                self.assertNotIn("pokemonReference", self.runner.provenance)
                for relative in ("verification.json", "CatalogPair.json", "pair-validation.json"):
                    (self.runner.evidence / "reports/pokemon-reference" / relative).unlink(missing_ok=True)
                for path in self.runner.reference_output.iterdir():
                    path.unlink()
                self.runner.reference_output.rmdir()

    def _assert_rehashed_typed_mutation_blocks_handoff(self, mutate):
        self._initialize_with_stage_state()

        def accept_legacy(_log):
            self._accept_exact_cache_pair()

        def changed_producer(args, log, env):
            self._write_reference_outputs(args, log, env)
            path = self.runner.reference_output / "verification.json"
            report = json.loads(path.read_bytes())
            previous = report["originalProjection"]
            mutate(previous["typedReads"])
            binding = previous["typedReadBinding"]
            original_digest = binding["valuesSHA256"]
            binding["valuesSHA256"] = hashlib.sha256(release_verification.reference_json_bytes(previous["typedReads"])).hexdigest()
            self.assertNotEqual(original_digest, binding["valuesSHA256"])
            path.write_text(json.dumps(report))
            self._reseal_pair_validation()
            return 0

        with (
            patch.object(self.runner, "_provision_crawler", return_value=None),
            patch.object(self.runner, "_package_provision", return_value=None),
            patch.object(self.runner, "_network_probe", return_value=None),
            patch.object(self.runner, "_select_legacy_catalog", side_effect=accept_legacy),
            patch.object(self.runner, "_run_process", side_effect=changed_producer),
        ):
            self.assertEqual(self.runner._catalog(), 2)
        self.assertEqual(self.runner.first_failure["gate"], "catalog_verify")
        self.assertIn("Incomplete typed Pokémon reference reads", self.runner.first_failure["message"])
        self.assertEqual(self.runner.first_failure["failureKind"], "candidate_binding")
        self.assertEqual(self.runner.cache_decision["pokemonReference"], {"status": "failed"})
        self.assertFalse(self.runner.cache_save_eligible)
        self.assertNotIn("pokemonReference", self.runner.provenance)
        self.assertEqual(self.runner.gates["stage_handoff_write"]["status"], "not_run")
        self.assertFalse((self.runner.evidence / "stage-handoff.json").exists())

    def test_handoff_rejects_rehashed_rotom_without_base_stats(self):
        self._assert_rehashed_typed_mutation_blocks_handoff(lambda typed: typed["rotom"][0].pop("base"))

    def test_handoff_rejects_rehashed_empty_scarlet_hidden_members(self):
        self._assert_rehashed_typed_mutation_blocks_handoff(lambda typed: typed["scarletRoleMembers"]["hidden"].clear())

    def test_app_handoff_rejects_old_receipt_and_scoped_artifact_substitution(self):
        self._initialize_with_stage_state()
        log, key, digest, source, lock, handoff = self._write_valid_stage_handoff()
        path = self.runner.evidence / "stage-handoff.json"
        old = dict(handoff, schemaVersion=3)
        old.pop("pokemonReference")
        path.write_text(json.dumps(old))
        with self.assertRaises(release_verification.GateFailure):
            self.runner._validate_stage_handoff(log)
        path.write_text(json.dumps(handoff))

        with (
            patch.object(self.runner, "_repository_state", return_value=handoff["repository"]),
            patch.object(ci_verification.catalog_cache, "build_catalog_fingerprint", return_value={"key": key}),
            patch.object(self.runner, "_observe_toolchain", return_value=self._toolchain_values()),
            patch.object(self.runner, "_snapshot_source_database", return_value=source),
            patch.object(self.runner, "_lock_snapshot", return_value=lock),
            patch.object(self.runner, "_resolve_simulator"),
        ):
            database = self.runner.reference_output / "PokemonReference.sqlite"
            report = self.runner.reference_output / "verification.json"
            retained = self.runner.evidence / handoff["pokemonReference"]["retainedReport"]
            for artifact in (database, report, retained):
                with self.subTest(artifact=artifact):
                    original = artifact.read_bytes()
                    artifact.write_bytes(original + b" ")
                    with self.assertRaises(release_verification.GateFailure):
                        self.runner._validate_stage_handoff(log)
                    artifact.write_bytes(original)
            sidecar = database.with_name(database.name + "-wal")
            sidecar.touch()
            with self.assertRaises(release_verification.GateFailure):
                self.runner._validate_stage_handoff(log)
            sidecar.unlink()
            with database.open("rb"), self.assertRaisesRegex(release_verification.GateFailure, "still open"):
                self.runner._validate_stage_handoff(log)
            report.unlink()
            report.symlink_to(retained)
            with self.assertRaises(release_verification.GateFailure):
                self.runner._validate_stage_handoff(log)

    def test_handoff_rechecks_migration_order_and_sqlite_named_user_index(self):
        self._initialize_with_stage_state()
        self._write_legacy_candidate()
        with patch.object(self.runner, "_run_process", side_effect=self._write_reference_outputs):
            self.runner._verify_pokemon_reference(self.runner.evidence / "logs/reference.log")
        receipt = self.runner.provenance["pokemonReference"]
        database = self.runner.reference_output / "PokemonReference.sqlite"
        output = self.runner.reference_output
        evidence_files = [
            self.runner.evidence / receipt["retainedReport"],
            self.runner.evidence / receipt["retainedArtifacts"]["pairDescriptor"],
            self.runner.evidence / receipt["retainedArtifacts"]["pairValidation"],
        ]
        pair_files = [database, output / "verification.json", output / "CatalogPair.json", output / "pair-validation.json"]
        original_files = {path: path.read_bytes() for path in (*pair_files, *evidence_files)}
        original_artifacts = json.loads(json.dumps(receipt["artifacts"]))
        for sql, error in (
            ("DELETE FROM grdb_migrations; INSERT INTO grdb_migrations VALUES ('native-reference-v2'), ('native-reference-v1');",
             "native migration history"),
            ("CREATE INDEX sqliteReviewIndex ON move(moveIndex);", "tables, indexes or constraints"),
        ):
            with self.subTest(sql=sql):
                for path, data in original_files.items():
                    path.write_bytes(data)
                receipt["artifacts"] = json.loads(json.dumps(original_artifacts))
                db = sqlite3.connect(database)
                try:
                    with db:
                        db.executescript(sql)
                finally:
                    db.close()
                self._rebind_mutated_native_artifact(receipt)
                with self.assertRaisesRegex(release_verification.GateFailure, error):
                    self.runner._bound_reference(receipt["legacySha256"])

    def test_app_handoff_rechecks_scope_even_with_matching_report_digests(self):
        self._initialize_with_stage_state()
        self._write_legacy_candidate()
        with (
            patch.object(self.runner, "_run_process", side_effect=self._write_reference_outputs),
            patch.object(self.runner, "_require_database_closed"),
        ):
            self.runner._verify_pokemon_reference(self.runner.evidence / "logs/reference.log")
        receipt = self.runner.provenance["pokemonReference"]
        report = self.runner.reference_output / "verification.json"
        retained = self.runner.evidence / receipt["retainedReport"]
        pair_validation = self.runner.reference_output / "pair-validation.json"
        retained_pair_validation = self.runner.evidence / receipt["retainedArtifacts"]["pairValidation"]
        original = report.read_bytes()
        for field, value in (("projectionVersion", 2), ("nativeArtifactClassification", "shipping"),
                             ("productionCatalog", "native"), ("exclusions", json.loads(original)["originalProjection"]["exclusions"]),
                             ("baselineManifestSHA256", receipt["artifacts"]["baseline"]["sha256"])):
            with self.subTest(field=field), patch.object(self.runner, "_require_database_closed"):
                altered = json.loads(original)
                altered[field] = value
                data = json.dumps(altered).encode()
                report_digest = hashlib.sha256(data).hexdigest()
                validation = json.loads(pair_validation.read_bytes())
                validation["semanticReportSha256"] = report_digest
                validation_data = json.dumps(validation).encode()
                report.write_bytes(data)
                retained.write_bytes(data)
                pair_validation.write_bytes(validation_data)
                retained_pair_validation.write_bytes(validation_data)
                receipt["artifacts"]["report"] = {"bytes": len(data), "sha256": report_digest}
                receipt["artifacts"]["pairValidation"] = {
                    "bytes": len(validation_data), "sha256": hashlib.sha256(validation_data).hexdigest()
                }
                with self.assertRaisesRegex(release_verification.GateFailure, "scope, exclusions or provenance"):
                    self.runner._bound_reference(receipt["legacySha256"])

    def test_rejected_exact_key_regenerates_without_attempting_same_key_save(self):
        self._initialize_with_stage_state()
        key = "pikadex-catalog-v1-" + "e" * 64
        self.runner.cache_fingerprint = {"key": key, "sha256": "e" * 64}
        log = self.runner.evidence / "logs" / "catalog_verify.log"

        def observe_restore(_log):
            self.runner.cache_restore = {
                "accepted": True,
                "cacheHit": "true",
                "matchedKey": key,
                "expectedKey": key,
                "forced": False,
            }
            self.runner.cache_decision = {"candidateValidation": {"status": "not_run"}}

        def reject_candidate(_log):
            self.runner.cache_decision["candidateValidation"] = {
                "status": "rejected_current_validation",
                "validatorExitCode": 6,
            }

        def generate(runner, _log):
            self._write_legacy_candidate()

        with (
            patch.object(self.runner, "_capture_cache_restore", side_effect=observe_restore),
            patch.object(self.runner, "_validate_exact_cache_candidate", side_effect=reject_candidate),
            patch.object(release_verification.VerificationRunner, "_select_legacy_catalog", new=generate),
            patch.object(self.runner, "_run_process", side_effect=self._write_reference_outputs) as verify_reference,
        ):
            self.runner._catalog_verify(log)

        verify_reference.assert_called_once()
        self.assertIn("moveBaseline", self.runner.provenance["pokemonReference"]["artifacts"])
        self.assertEqual(self.runner.cache_decision["generation"]["status"], "passed")
        self.assertEqual(
            self.runner.cache_decision["candidateValidation"]["validatorExitCode"],
            6,
        )
        self.assertEqual(
            self.runner.cache_decision["savePreparation"]["status"],
            "skipped_exact_key_observed",
        )
        self.assertFalse(self.runner.cache_save_eligible)

    def test_cached_candidate_validation_accepts_only_freshly_validated_bytes(self):
        self._initialize_with_stage_state()
        key = "pikadex-catalog-v1-" + "a" * 64
        cached = self.root / "cached.sqlite"
        cached.write_bytes(b"cached database")
        digest = release_verification.sha256_file(cached)
        semantic_digest = "4" * 64
        generation = {
            "sourceCommit": "1" * 40,
            "pipelineManifestSha256": "2" * 64,
            "crawlerRevision": "3" * 40,
            "semanticDigest": semantic_digest,
            "workflowRunId": "123456789",
            "workflowRunAttempt": "1",
        }
        self.runner.cache_fingerprint = self._cache_fingerprint_for_generation(
            key, "a" * 64, generation
        )
        pair_descriptor_sha256 = "5" * 64
        pair_artifacts = self._mock_cached_pair_artifacts(pair_descriptor_sha256)
        self._write_cache_candidate_reports(digest, cached.stat().st_size, semantic_digest)
        log = self.runner.evidence / "logs" / "catalog_verify.log"
        self.runner.provenance = {}
        self.runner.cache_decision = {"candidateValidation": {"status": "not_run"}}

        with (
            patch.object(
                ci_verification.catalog_cache,
                "inspect_cache_payload",
                return_value={
                    "candidate": cached,
                    "sha256": digest,
                    "bytes": cached.stat().st_size,
                    "generation": generation,
                },
            ),
            patch.object(self.runner, "_run_process", return_value=0) as validate,
            patch.object(
                ci_verification.catalog_cache,
                "copy_cached_candidate",
                return_value={
                    "sha256": digest,
                    "bytes": cached.stat().st_size,
                    "pairDescriptorSha256": pair_descriptor_sha256,
                },
            ),
            patch.object(self.runner, "_reference_artifacts", return_value=pair_artifacts),
            patch.object(self.runner, "_require_reference_report"),
        ):
            self.runner._validate_exact_cache_candidate(log)

        self.assertEqual(validate.call_args.args[0][1], "validate-cached")
        self.assertEqual(self.runner.cache_decision["candidateValidation"]["status"], "passed")
        self.assertEqual(self.runner.provenance["candidateDatabase"]["sha256"], digest)
        self.assertEqual(
            self.runner.provenance["candidateDatabase"]["generationMode"],
            "exact cache restore; current validation passed",
        )
        self.assertEqual(
            json.loads(
                (self.runner.evidence / "reports" / "pipeline" / "validation.json").read_text()
            )["semanticDigest"],
            semantic_digest,
        )

    def test_non_object_fresh_validation_report_rejects_cache_candidate_safely(self):
        self._initialize_with_stage_state()
        key = "pikadex-catalog-v1-" + "d" * 64
        cached = self.root / "cached.sqlite"
        cached.write_bytes(b"cached database")
        digest = release_verification.sha256_file(cached)
        semantic_digest = "4" * 64
        generation = {
            "sourceCommit": "1" * 40,
            "pipelineManifestSha256": "2" * 64,
            "crawlerRevision": "3" * 40,
            "semanticDigest": semantic_digest,
            "workflowRunId": "123456789",
            "workflowRunAttempt": "1",
        }
        self.runner.cache_fingerprint = self._cache_fingerprint_for_generation(
            key, "d" * 64, generation
        )
        self._write_cache_candidate_reports(digest, cached.stat().st_size, semantic_digest)
        (self.runner.cache_candidate_output / "reports" / "validation.json").write_text(
            "[]\n", encoding="utf-8"
        )
        candidate = {
            "candidate": cached,
            "sha256": digest,
            "bytes": cached.stat().st_size,
            "generation": generation,
        }
        self.runner.provenance = {}
        self.runner.cache_decision = {"candidateValidation": {"status": "not_run"}}

        with (
            patch.object(ci_verification.catalog_cache, "inspect_cache_payload", return_value=candidate),
            patch.object(self.runner, "_run_process", return_value=0),
            patch.object(ci_verification.catalog_cache, "copy_cached_candidate") as import_candidate,
        ):
            self.runner._validate_exact_cache_candidate(
                self.runner.evidence / "logs" / "catalog_verify.log"
            )

        import_candidate.assert_not_called()
        self.assertEqual(
            self.runner.cache_decision["candidateValidation"]["status"],
            "rejected_cache_provenance",
        )
        capture = json.loads(
            (self.runner.evidence / "reports" / "rejected-cache-candidate" / "capture.json").read_text()
        )
        self.assertEqual(capture["reports"]["validation.json"]["status"], "captured")

    def test_cached_candidate_validation_separates_rejection_from_infrastructure(self):
        key = "pikadex-catalog-v1-" + "2" * 64

        def fresh_runner(name):
            self.root = Path(self.temporary_directory.name) / name / "verification"
            with patch.dict(os.environ, {"PIKADEX_RELEASE_BUILD_ROOT": str(self.root)}):
                self.runner = ci_verification.CICatalogVerificationRunner()
                self._initialize_with_stage_state()
            self.runner.cache_fingerprint = {"key": key, "sha256": "2" * 64}
            return self.runner

        runner = fresh_runner("payload-rejection")
        log = runner.evidence / "logs" / "catalog_verify.log"
        with patch.object(
            ci_verification.catalog_cache,
            "inspect_cache_payload",
            side_effect=ci_verification.catalog_cache.CacheCandidateRejected("wrong payload"),
        ):
            runner._validate_exact_cache_candidate(log)
        self.assertEqual(runner.cache_decision["candidateValidation"]["status"], "rejected_payload")
        payload_capture = json.loads(
            (runner.evidence / "reports" / "rejected-cache-candidate" / "capture.json").read_text()
        )
        self.assertEqual(payload_capture["reports"]["validation.json"]["status"], "missing")

        runner = fresh_runner("validation-rejection")
        log = runner.evidence / "logs" / "catalog_verify.log"
        cached = runner.root / "cached.sqlite"
        cached.write_bytes(b"cached database")
        candidate = {
            "candidate": cached,
            "sha256": "3" * 64,
            "bytes": cached.stat().st_size,
            "generation": {
                "sourceCommit": "1" * 40,
                "pipelineManifestSha256": "2" * 64,
                "crawlerRevision": "3" * 40,
                "semanticDigest": "4" * 64,
                "workflowRunId": "123456789",
                "workflowRunAttempt": "1",
            },
        }
        with (
            patch.object(ci_verification.catalog_cache, "inspect_cache_payload", return_value=candidate),
            patch.object(runner, "_run_process", return_value=6),
        ):
            runner._validate_exact_cache_candidate(log)
        self.assertEqual(runner.cache_decision["candidateValidation"]["status"], "rejected_current_validation")
        validation_capture = json.loads(
            (runner.evidence / "reports" / "rejected-cache-candidate" / "capture.json").read_text()
        )
        self.assertEqual(validation_capture["reports"]["validation.json"]["status"], "missing")

        runner = fresh_runner("validation-infrastructure-failure")
        log = runner.evidence / "logs" / "catalog_verify.log"
        cached = runner.root / "cached.sqlite"
        cached.write_bytes(b"cached database")
        candidate["candidate"] = cached
        candidate["bytes"] = cached.stat().st_size
        with (
            patch.object(ci_verification.catalog_cache, "inspect_cache_payload", return_value=candidate),
            patch.object(runner, "_run_process", return_value=7),
        ):
            with self.assertRaises(release_verification.GateFailure) as failure:
                runner._validate_exact_cache_candidate(log)
        self.assertEqual(failure.exception.failure_kind, "infrastructure_unavailable")
        infrastructure_capture = json.loads(
            (runner.evidence / "reports" / "rejected-cache-candidate" / "capture.json").read_text()
        )
        self.assertEqual(infrastructure_capture["reports"]["validation.json"]["status"], "missing")

        runner = fresh_runner("preflight-rejection")
        log = runner.evidence / "logs" / "catalog_verify.log"
        cached = runner.root / "cached.sqlite"
        cached.write_bytes(b"cached database")
        candidate["candidate"] = cached
        candidate["bytes"] = cached.stat().st_size

        def write_failed_preflight(arguments, _log, _environment):
            preflight_path = Path(arguments[arguments.index("--output-dir") + 1]) / "reports" / "preflight.json"
            preflight_path.parent.mkdir(parents=True, exist_ok=True)
            preflight_path.write_text(json.dumps({"passed": False}), encoding="utf-8")
            return 2

        with (
            patch.object(ci_verification.catalog_cache, "inspect_cache_payload", return_value=candidate),
            patch.object(runner, "_run_process", side_effect=write_failed_preflight),
        ):
            with self.assertRaises(release_verification.GateFailure) as failure:
                runner._validate_exact_cache_candidate(log)
        self.assertEqual(failure.exception.failure_kind, "input_drift")
        self.assertEqual(runner.cache_decision["candidateValidation"]["status"], "source_input_drift")
        preflight_capture = json.loads(
            (runner.evidence / "reports" / "rejected-cache-candidate" / "capture.json").read_text()
        )
        self.assertEqual(preflight_capture["reports"]["preflight.json"]["status"], "captured")
        self.assertEqual(preflight_capture["reports"]["validation.json"]["status"], "missing")

    def test_rejected_candidate_reports_are_retained_separately_from_fresh_generation(self):
        self._initialize_with_stage_state()
        key = "pikadex-catalog-v1-" + "c" * 64
        generation = {
            "sourceCommit": "1" * 40,
            "pipelineManifestSha256": "2" * 64,
            "crawlerRevision": "3" * 40,
            "semanticDigest": "4" * 64,
            "workflowRunId": "123456789",
            "workflowRunAttempt": "1",
        }
        cached = self.root / "cached.sqlite"
        cached.write_bytes(b"cached database")
        self.runner.cache_fingerprint = {"key": key, "sha256": "c" * 64}
        self.runner.provenance = {}
        log = self.runner.evidence / "logs" / "catalog_verify.log"

        def observe_restore(_log):
            self.runner.cache_restore = {
                "accepted": True,
                "cacheHit": "true",
                "matchedKey": key,
                "expectedKey": key,
                "forced": False,
            }
            self.runner.cache_decision = {"candidateValidation": {"status": "not_run"}}

        def write_rejected_reports(arguments, _log, _environment):
            report_root = Path(arguments[arguments.index("--output-dir") + 1]) / "reports"
            report_root.mkdir(parents=True, exist_ok=True)
            (report_root / "preflight.json").write_text(
                json.dumps({"passed": True, "origin": "cache-candidate"}), encoding="utf-8"
            )
            (report_root / "preflight.txt").write_text("cache preflight\n", encoding="utf-8")
            (report_root / "validation.json").write_text(
                json.dumps({"passed": False, "origin": "cache-candidate"}), encoding="utf-8"
            )
            (report_root / "validation.txt").write_text("cache validation rejected\n", encoding="utf-8")
            (report_root / "cache-candidate-validation.json").write_text("{}\n", encoding="utf-8")
            return 6

        def generate_from_sources(runner, _log):
            report_root = runner.pipeline_output / "reports"
            report_root.mkdir(parents=True, exist_ok=True)
            (report_root / "preflight.json").write_text(
                json.dumps({"passed": True, "origin": "fresh-generation"}), encoding="utf-8"
            )
            (report_root / "validation.json").write_text(
                json.dumps({"passed": True, "origin": "fresh-generation"}), encoding="utf-8"
            )
            runner.provenance["candidateDatabase"] = {"sha256": "f" * 64, "bytes": 17}

        with (
            patch.object(self.runner, "_capture_cache_restore", side_effect=observe_restore),
            patch.object(
                ci_verification.catalog_cache,
                "inspect_cache_payload",
                return_value={
                    "candidate": cached,
                    "sha256": "a" * 64,
                    "bytes": len(b"cached database"),
                    "generation": generation,
                },
            ),
            patch.object(self.runner, "_run_process", side_effect=write_rejected_reports),
            patch.object(
                release_verification.VerificationRunner,
                "_select_legacy_catalog",
                new=generate_from_sources,
            ),
            patch.object(self.runner, "_verify_pokemon_reference") as verify_reference,
        ):
            self.runner._catalog_verify(log)

        rejected_root = self.runner.evidence / "reports" / "rejected-cache-candidate"
        capture = json.loads((rejected_root / "capture.json").read_text(encoding="utf-8"))
        self.assertEqual(capture["reports"]["validation.json"]["status"], "captured")
        self.assertEqual(
            json.loads((rejected_root / "validation.json").read_text(encoding="utf-8"))["origin"],
            "cache-candidate",
        )
        self.assertEqual(
            json.loads((self.runner.pipeline_output / "reports" / "preflight.json").read_text())["origin"],
            "fresh-generation",
        )
        self.assertNotEqual(
            self.runner.cache_candidate_output,
            self.runner.pipeline_output,
        )

    def test_cache_preflight_failure_retains_available_report_and_records_missing_reports(self):
        self._initialize_with_stage_state()
        key = "pikadex-catalog-v1-" + "b" * 64
        self.runner.cache_fingerprint = {"key": key, "sha256": "b" * 64}
        cached = self.root / "cached.sqlite"
        cached.write_bytes(b"cached database")

        def write_failed_preflight(arguments, _log, _environment):
            report_root = Path(arguments[arguments.index("--output-dir") + 1]) / "reports"
            report_root.mkdir(parents=True, exist_ok=True)
            (report_root / "preflight.json").write_text(
                json.dumps({"passed": False}), encoding="utf-8"
            )
            return 2

        with (
            patch.object(
                ci_verification.catalog_cache,
                "inspect_cache_payload",
                return_value={
                    "candidate": cached,
                    "sha256": "a" * 64,
                    "bytes": len(b"cached database"),
                    "generation": {
                        "sourceCommit": "1" * 40,
                        "pipelineManifestSha256": "2" * 64,
                        "crawlerRevision": "3" * 40,
                        "semanticDigest": "4" * 64,
                        "workflowRunId": "123456789",
                        "workflowRunAttempt": "1",
                    },
                },
            ),
            patch.object(self.runner, "_run_process", side_effect=write_failed_preflight),
        ):
            with self.assertRaises(release_verification.GateFailure) as failure:
                self.runner._validate_exact_cache_candidate(
                    self.runner.evidence / "logs" / "catalog_verify.log"
                )

        self.assertEqual(failure.exception.failure_kind, "input_drift")
        rejected_root = self.runner.evidence / "reports" / "rejected-cache-candidate"
        capture = json.loads((rejected_root / "capture.json").read_text(encoding="utf-8"))
        self.assertEqual(capture["reports"]["preflight.json"]["status"], "captured")
        self.assertEqual(capture["reports"]["validation.json"]["status"], "missing")

    def test_rejected_report_capture_does_not_follow_symlinked_cache_output_root(self):
        self._initialize_with_stage_state()
        external_reports = self.root / "outside-cache-output" / "reports"
        external_reports.mkdir(parents=True)
        (external_reports / "preflight.json").write_text("outside evidence\n", encoding="utf-8")
        self.runner.cache_candidate_output.symlink_to(
            external_reports.parent, target_is_directory=True
        )

        self.runner._retain_rejected_candidate_reports("Cached-candidate output was unsafe")

        rejected_root = self.runner.evidence / "reports" / "rejected-cache-candidate"
        capture = json.loads((rejected_root / "capture.json").read_text(encoding="utf-8"))
        self.assertTrue(
            all(record["status"] == "unsafe" for record in capture["reports"].values())
        )
        self.assertFalse((rejected_root / "preflight.json").exists())

    def test_warm_hit_provenance_retains_the_cached_generation_identity(self):
        self._initialize_with_stage_state()
        key = "pikadex-catalog-v1-" + "8" * 64
        generation = {
            "sourceCommit": "1" * 40,
            "pipelineManifestSha256": "2" * 64,
            "crawlerRevision": "3" * 40,
            "semanticDigest": "4" * 64,
            "workflowRunId": "123456789",
            "workflowRunAttempt": "1",
        }
        self.runner.cache_fingerprint = self._cache_fingerprint_for_generation(key, "8" * 64, generation)
        pair_descriptor_sha256 = "5" * 64
        pair_artifacts = self._mock_cached_pair_artifacts(pair_descriptor_sha256)
        candidate = {
            "candidate": self.root / "cached.sqlite",
            "sha256": "a" * 64,
            "bytes": 31,
            "generation": generation,
        }
        self._write_cache_candidate_reports(candidate["sha256"], candidate["bytes"], "4" * 64)
        log = self.runner.evidence / "logs" / "catalog_verify.log"
        with (
            patch.object(ci_verification.catalog_cache, "inspect_cache_payload", return_value=candidate),
            patch.object(self.runner, "_run_process", return_value=0),
            patch.object(
                ci_verification.catalog_cache,
                "copy_cached_candidate",
                return_value={
                    "sha256": "a" * 64,
                    "bytes": 31,
                    "pairDescriptorSha256": pair_descriptor_sha256,
                },
            ),
            patch.object(self.runner, "_reference_artifacts", return_value=pair_artifacts),
            patch.object(self.runner, "_require_reference_report"),
        ):
            self.runner._validate_exact_cache_candidate(log)

        self.assertEqual(self.runner.provenance["candidateDatabase"]["cachedGeneration"], generation)
        self.assertEqual(self.runner.cache_decision["candidateValidation"]["cachedGeneration"], generation)

        with patch.object(
            ci_verification.catalog_cache,
            "inspect_cache_payload",
            side_effect=ci_verification.catalog_cache.CacheCandidateInfrastructureError("disk read failed"),
        ):
            with self.assertRaises(release_verification.GateFailure) as failure:
                self.runner._validate_exact_cache_candidate(log)
        self.assertEqual(failure.exception.failure_kind, "infrastructure_unavailable")

    def test_cache_action_success_without_publication_log_remains_unconfirmed(self):
        self._initialize_with_stage_state()
        key = "pikadex-catalog-v1-" + "4" * 64
        self.runner.cache_fingerprint = {"key": key, "sha256": "4" * 64}
        with patch.dict(
            os.environ,
            {
                "PIKADEX_CACHE_RESTORE_OUTCOME": "success",
                "PIKADEX_CACHE_RESTORE_HIT": "false",
                "PIKADEX_CACHE_PRIMARY_KEY": key,
                "PIKADEX_CACHE_MATCHED_KEY": "",
                "PIKADEX_CACHE_SAVE_ATTEMPTED": "true",
                "PIKADEX_CACHE_SAVE_OUTCOME": "success",
                "PIKADEX_CACHE_SAVE_ACTION_LOG": "",
                "PIKADEX_CACHE_LOOKUP_KEY": "",
            },
        ):
            self.runner._record_cache_action_outcomes()

        evidence = json.loads((self.runner.evidence / "cache-actions.json").read_text())
        self.assertEqual(evidence["save"]["status"], "unconfirmed")
        self.assertIn("does not confirm publication", evidence["publicationEvidenceLimit"])

    def test_finalizer_recovers_missing_stage_state_without_losing_prior_evidence(self):
        self._initialize_with_stage_state()
        retained = self.runner.evidence / "logs" / "catalog_verify.log"
        retained.write_text("catalog log retained\n", encoding="utf-8")
        self.runner.stage_state_path.unlink()

        with (
            patch.object(self.runner, "_source_database_integrity", return_value=None),
            patch.object(self.runner, "_evidence_completeness", return_value=None),
        ):
            result = self.runner._finalize()

        self.assertEqual(result, 2)
        self.assertEqual(retained.read_text(encoding="utf-8"), "catalog log retained\n")
        manifest = json.loads((self.runner.evidence / "manifest.json").read_text())
        self.assertEqual(manifest["firstFailure"]["failureKind"], "incomplete")
        self.assertEqual(manifest["firstFailure"]["gate"], "stage_state_recovery")

    def test_repository_state_and_toolchain_identity_are_recorded(self):
        self._initialize_with_stage_state()
        state = self.runner._repository_state()
        self.assertRegex(state["head"], r"^[0-9a-f]{40}$")
        self.assertRegex(state["tree"], r"^[0-9a-f]{40}$")
        self.assertRegex(state["trackedDiffSha256"], r"^[0-9a-f]{64}$")
        self.assertRegex(state["untrackedSha256"], r"^[0-9a-f]{64}$")

        toolchain = self.runner.evidence / "toolchain.json"
        toolchain.write_text(
            json.dumps(self._toolchain_values()),
            encoding="utf-8",
        )
        self.assertEqual(
            self.runner._toolchain_fingerprint_fields(),
            {
                "xcode": "Xcode 27.2",
                "swift": "Swift 6.2",
                "pythonVersion": "3.14.0",
                "macOSVersion": "27.0",
                "macOSBuild": "26A123",
                "macOSSDK": "27.0",
                "macOSSDKBuild": "26A123",
                "architecture": "arm64",
            },
        )

    def test_initialization_failure_creates_owned_finalization_evidence(self):
        self.runner._initialize_failure_evidence("Xcode tools were unavailable")

        manifest = json.loads((self.runner.evidence / "manifest.json").read_text())
        state = json.loads(self.runner.stage_state_path.read_text())
        self.assertEqual(manifest["initializationState"], "failed")
        self.assertEqual(manifest["firstFailure"]["message"], "Xcode tools were unavailable")
        self.assertEqual(state["task"], ci_verification.VERIFICATION_PURPOSE)
        self.assertTrue((self.runner.root_marker).is_file())

    def test_initialization_failure_preserves_current_workflow_diagnostics(self):
        self.runner.root.mkdir(parents=True)
        self.runner.root_marker.write_text(
            "PikaDex A2 verification runner owns this directory.\n",
            encoding="utf-8",
        )
        diagnostics = self.runner.evidence / "hosted-simulator-diagnostics"
        diagnostics.mkdir(parents=True)
        status = diagnostics / "collection-status.txt"
        status.write_text(
            "workflow_run_id=123456789\n"
            "workflow_run_attempt=3\n"
            f"workflow_file_sha={os.environ['GITHUB_WORKFLOW_SHA']}\n"
            f"workflow_ref={os.environ['GITHUB_WORKFLOW_REF']}\n",
            encoding="utf-8",
        )

        self.runner._initialize_failure_evidence("Xcode tools were unavailable")

        self.assertEqual(status.read_text(encoding="utf-8").splitlines()[0], "workflow_run_id=123456789")
        manifest = json.loads((self.runner.evidence / "manifest.json").read_text())
        self.assertEqual(manifest["initializationState"], "failed")
        self.assertEqual(manifest["firstFailure"]["message"], "Xcode tools were unavailable")

    def test_initialization_failure_rejects_diagnostics_from_another_workflow_attempt(self):
        self.runner.root.mkdir(parents=True)
        self.runner.root_marker.write_text(
            "PikaDex A2 verification runner owns this directory.\n",
            encoding="utf-8",
        )
        diagnostics = self.runner.evidence / "hosted-simulator-diagnostics"
        diagnostics.mkdir(parents=True)
        status = diagnostics / "collection-status.txt"
        stale_status = (
            "workflow_run_id=stale-run\n"
            "workflow_run_attempt=3\n"
            f"workflow_file_sha={os.environ['GITHUB_WORKFLOW_SHA']}\n"
            f"workflow_ref={os.environ['GITHUB_WORKFLOW_REF']}\n"
        )
        status.write_text(stale_status, encoding="utf-8")

        with self.assertRaisesRegex(release_verification.VerificationError, "Existing evidence was preserved"):
            self.runner._initialize_failure_evidence("Xcode tools were unavailable")

        self.assertFalse((self.runner.evidence / "manifest.json").exists())
        self.assertEqual(status.read_text(encoding="utf-8"), stale_status)

    def test_evidence_recovery_records_a_labeled_baseline_when_initialization_was_incomplete(self):
        self._initialize_with_stage_state()
        provenance_path = self.runner.evidence / "provenance.json"
        provenance = json.loads(provenance_path.read_text())
        provenance.pop("sourceDatabaseBefore")
        provenance["packageLock"].pop("sha256Before")
        provenance_path.write_text(json.dumps(provenance), encoding="utf-8")

        self.runner._restore_from_existing_evidence()

        recovered = json.loads(provenance_path.read_text())
        self.assertIn("failureRecoveryBaseline", recovered)
        self.assertIn("sourceDatabase", recovered["failureRecoveryBaseline"])
        self.assertEqual(self.runner.first_failure["gate"], "stage_state_recovery")

    def test_cold_cache_miss_prepares_payload_only_after_source_verification(self):
        self._initialize_with_stage_state()
        key = "pikadex-catalog-v1-" + "5" * 64
        self.runner.cache_fingerprint = {"key": key, "sha256": "5" * 64}
        self.runner.provenance.update(
            {
                "source": {"head": "a" * 40},
                "pipelineManifest": {"sha256": "b" * 64},
                "crawler": {"revisionObserved": "c" * 40},
            }
        )
        validation_directory = self.runner.pipeline_output / "reports"
        validation_directory.mkdir(parents=True)
        (validation_directory / "validation.json").write_text(
            json.dumps({"semanticDigest": "d" * 64}),
            encoding="utf-8",
        )
        log = self.runner.evidence / "logs" / "catalog_verify.log"

        def observe_miss(_log):
            self.runner.cache_restore = {
                "accepted": False,
                "cacheHit": "false",
                "matchedKey": "",
                "expectedKey": key,
                "forced": False,
            }
            self.runner.cache_decision = {"savePreparation": {"status": "not_run"}}

        def generate(runner, _log):
            runner.provenance["candidateDatabase"] = {"sha256": "e" * 64, "bytes": 31}

        with (
            patch.object(self.runner, "_capture_cache_restore", side_effect=observe_miss),
            patch.object(self.runner, "_validate_exact_cache_candidate") as validate_cache,
            patch.object(ci_verification.catalog_cache, "clear_partial_cache_payload"),
            patch.object(ci_verification.catalog_cache, "write_cache_payload", return_value={"sha256": "e" * 64, "bytes": 31}) as prepare_save,
            patch.object(release_verification.VerificationRunner, "_select_legacy_catalog", new=generate),
            patch.object(self.runner, "_verify_pokemon_reference") as verify_reference,
        ):
            self.runner._catalog_verify(log)

        validate_cache.assert_not_called()
        prepare_save.assert_called_once()
        self.assertTrue(self.runner.cache_save_eligible)
        self.assertEqual(self.runner.cache_decision["savePreparation"]["status"], "ready")
        verify_reference.assert_called_once_with(log)
        self.assertEqual(self.runner.cache_decision["generation"]["status"], "passed")

    def test_forced_run_generates_without_cache_staging_or_payload_operations(self):
        self._initialize_with_stage_state()
        key = "pikadex-catalog-v1-" + "7" * 64
        self.runner.cache_fingerprint = {
            "key": key,
            "sha256": "7" * 64,
            "cacheUsable": False,
            "cacheStaging": {"status": "bypassed"},
        }
        log = self.runner.evidence / "logs" / "catalog_verify.log"

        def observe_forced(_log):
            self.runner.cache_restore = {"forced": True, "accepted": False, "expectedKey": key}
            self.runner.cache_decision = {
                "forcedUncached": True,
                "candidateValidation": {"status": "not_run"},
                "savePreparation": {"status": "not_run"},
            }

        def generate(runner, _log):
            runner.provenance["candidateDatabase"] = {"sha256": "f" * 64, "bytes": 17}

        with (
            patch.dict(os.environ, {"PIKADEX_CACHE_FORCED": "true"}),
            patch.object(self.runner, "_capture_cache_restore", side_effect=observe_forced),
            patch.object(ci_verification.catalog_cache, "clear_partial_cache_payload") as clear_payload,
            patch.object(ci_verification.catalog_cache, "write_cache_payload") as write_payload,
            patch.object(release_verification.VerificationRunner, "_select_legacy_catalog", new=generate),
            patch.object(self.runner, "_verify_pokemon_reference") as verify_reference,
        ):
            self.runner._catalog_verify(log)

        self.assertEqual(self.runner.provenance["candidateDatabase"]["sha256"], "f" * 64)
        clear_payload.assert_not_called()
        write_payload.assert_not_called()
        self.assertEqual(self.runner.cache_decision["savePreparation"]["status"], "bypassed")
        self.assertFalse(self.runner.cache_save_eligible)

    def test_cache_staging_failure_allows_canonical_generation_without_save(self):
        self._initialize_with_stage_state()
        key = "pikadex-catalog-v1-" + "9" * 64
        self.runner.cache_fingerprint = {
            "key": key,
            "sha256": "9" * 64,
            "cacheUsable": False,
            "cacheStaging": {"status": "unavailable", "reason": "cache root is read-only"},
        }
        log = self.runner.evidence / "logs" / "catalog_verify.log"

        def observe_miss(_log):
            self.runner.cache_restore = {
                "forced": False,
                "accepted": False,
                "cacheHit": "false",
                "matchedKey": "",
                "expectedKey": key,
            }
            self.runner.cache_decision = {
                "forcedUncached": False,
                "candidateValidation": {"status": "not_run"},
                "savePreparation": {"status": "not_run"},
            }

        def generate(runner, _log):
            runner.provenance["candidateDatabase"] = {"sha256": "e" * 64, "bytes": 23}

        with (
            patch.object(self.runner, "_capture_cache_restore", side_effect=observe_miss),
            patch.object(ci_verification.catalog_cache, "clear_partial_cache_payload") as clear_payload,
            patch.object(ci_verification.catalog_cache, "write_cache_payload") as write_payload,
            patch.object(release_verification.VerificationRunner, "_select_legacy_catalog", new=generate),
            patch.object(self.runner, "_verify_pokemon_reference") as verify_reference,
        ):
            self.runner._catalog_verify(log)

        self.assertEqual(self.runner.provenance["candidateDatabase"]["sha256"], "e" * 64)
        clear_payload.assert_not_called()
        write_payload.assert_not_called()
        self.assertEqual(self.runner.cache_decision["savePreparation"]["status"], "unavailable")
        self.assertEqual(self.runner.cache_decision["savePreparation"]["reason"], "cache root is read-only")
        self.assertFalse(self.runner.cache_save_eligible)

    def test_catalog_and_app_stage_loops_record_all_gate_transitions(self):
        self._initialize_with_stage_state()
        output = self.root / "github-output.txt"

        def catalog_action(_log):
            self.runner.cache_save_eligible = True
            self.runner.cache_decision = {"savePreparation": {"status": "ready"}}

        with (
            patch.dict(os.environ, {"GITHUB_OUTPUT": str(output)}),
            patch.object(self.runner, "_provision_crawler", return_value=None),
            patch.object(self.runner, "_package_provision", return_value=None),
            patch.object(self.runner, "_network_probe", return_value=None),
            patch.object(self.runner, "_catalog_verify", side_effect=catalog_action),
            patch.object(self.runner, "_verify_candidate_binding", return_value=None),
            patch.object(self.runner, "_write_stage_handoff", return_value=None),
        ):
            self.assertEqual(self.runner._catalog(), 0)

        self.assertIn("cache_save_eligible=true", output.read_text(encoding="utf-8"))

        with (
            patch.object(self.runner, "_validate_stage_handoff", return_value=None),
            patch.object(self.runner, "_app_build", return_value=None),
            patch.object(self.runner, "_provision_disposable_ui_simulator", return_value=None),
            patch.object(self.runner, "_enumerate_suite", return_value=None),
            patch.object(self.runner, "_build_for_testing", return_value=None),
            patch.object(self.runner, "_execute_suite", return_value=None),
        ):
            self.assertEqual(self.runner._app(), 0)

        self.assertEqual(self.runner.gates["stage_handoff_validation"]["status"], "passed")
        self.assertEqual(self.runner.gates["disposable_simulator_provision"]["status"], "passed")
        for suite in self.runner.configuration["suites"]:
            self.assertEqual(self.runner.gates[f"enumerate_{suite['name']}"]["status"], "passed")
            self.assertEqual(self.runner.gates[f"execute_{suite['name']}"]["status"], "passed")

    def test_modules_commands_keep_existing_actions_and_macro_scope(self):
        for runner_type, expected in ((release_verification.VerificationRunner, 0),
                                      (ci_verification.CICatalogVerificationRunner, 1)):
            with patch.dict(os.environ, GITHUB_ACTIONS="true"):
                runner = runner_type()
            suite = runner._modules_suite()
            destination = "platform=iOS Simulator,id=base"
            runner.simulator_destination = destination
            runner.suite_records["Modules"] = {}
            runner.evidence.mkdir(exist_ok=True, parents=True)
            with (
                patch.object(runner, "_check_modules_inputs"),
                patch.object(runner, "_reference_artifacts", return_value={"pair": {
                    "nativeSha256": "a" * 64, "descriptorSha256": "b" * 64,
                }}),
                patch.object(runner, "_require_process", side_effect=RuntimeError("captured")) as enumeration,
                patch.object(runner, "_run_process", side_effect=RuntimeError("captured")) as execution,
            ):
                with self.assertRaisesRegex(RuntimeError, "captured"):
                    runner._enumerate_suite(suite, self.root / "enumeration")
                with self.assertRaisesRegex(RuntimeError, "captured"):
                    runner._execute_suite(suite, self.root / "execution")
            for call in (enumeration, execution):
                command = call.call_args.args[0]
                self.assertEqual(command[1], "test")
                self.assertEqual(command[command.index("-destination") + 1], destination)
                self.assertEqual(command.count("-skipMacroValidation"), expected)
                self.assertNotIn("-skipPackagePluginValidation", command)
                self.assertTrue(set(release_verification.XCODE_OFFLINE_FLAGS).issubset(command))
                self.assertEqual("-enumerate-tests" in command, call is enumeration)
                self.assertEqual(command[command.index("-testLanguage") + 1], "en")
                self.assertEqual(command[command.index("-testRegion") + 1], "US")
            self.assertEqual(enumeration.call_args.args[2]["TEST_RUNNER_TZ"], "UTC")
            self.assertEqual(execution.call_args.kwargs["env"]["TEST_RUNNER_TZ"], "UTC")

    def test_stage_state_retains_disposable_simulator_ownership_fields(self):
        self._initialize_with_stage_state()
        self.runner.ui_simulator_destination = "platform=iOS Simulator,id=B3DFF729-23BC-4A48-91D4-6DF11BDA04F4"
        self.runner.ui_simulator_info = {
            "name": "PikaDex User Journey Disposable test",
            "identifier": "B3DFF729-23BC-4A48-91D4-6DF11BDA04F4",
            "runtime": "com.apple.CoreSimulator.SimRuntime.iOS-27-0",
            "deviceTypeIdentifier": "com.apple.CoreSimulator.SimDeviceType.iPhone-17",
        }
        self.runner.ui_simulator_owner_token = "owner-token"
        self.runner._save_stage_state()

        resumed = ci_verification.CICatalogVerificationRunner()
        resumed._load_stage_state()

        self.assertEqual(resumed.ui_simulator_destination, self.runner.ui_simulator_destination)
        self.assertEqual(resumed.ui_simulator_info, self.runner.ui_simulator_info)
        self.assertEqual(resumed.ui_simulator_owner_token, "owner-token")

    def test_optional_simulator_collection_brackets_unconditional_finalization(self):
        workflow = (ci_verification.release.REPOSITORY_ROOT / ".github/workflows/ci.yml").read_text()
        snapshot = workflow.index("Scripts.capture_simulator_failure snapshot")
        finalize = workflow.index("      - name: Finalize verification evidence")
        collect = workflow.index("      - name: Collect simulator failure logs")
        upload = workflow.index("      - name: Upload verification evidence")
        self.assertLess(snapshot, finalize)
        self.assertLess(finalize, collect)
        self.assertLess(collect, upload)
        self.assertIn("if: always()", workflow[finalize:collect])
        upload_step = workflow[upload:]
        self.assertIn("always()", upload_step)
        self.assertIn("if-no-files-found: error", upload_step)
        self.assertIn("path: ${{ runner.temp }}/PikaDex-A2/evidence/", upload_step)
        self.assertIn("steps.finalize_verification.outputs.terminal_run_state == 'passed'", upload_step)
        self.assertIn("steps.finalize_verification.outputs.terminal_run_state == 'failed'", upload_step)
        self.assertIn("steps.finalize_verification.outputs.terminal_run_id == github.run_id", upload_step)
        self.assertIn("steps.finalize_verification.outputs.terminal_run_attempt == github.run_attempt", upload_step)
        self.assertIn("steps.finalize_verification.outputs.terminal_workflow_ref == github.workflow_ref", upload_step)
        self.assertIn("steps.finalize_verification.outputs.terminal_workflow_sha == github.workflow_sha", upload_step)
        self.assertNotIn("steps.finalize_verification.outcome == 'success'", upload_step)
        finalizer_step = workflow[finalize:].split("      - name: Guard simulator failure log collection", 1)[0]
        self.assertNotIn("continue-on-error", finalizer_step)
        self.assertIn("continue-on-error: true", workflow[collect:upload])
        self.assertIn("--publish-staged", workflow[:snapshot])

    def test_finalize_keeps_success_when_optional_diagnostics_are_absent(self):
        self._initialize_with_stage_state()
        outcomes = {
            f"PIKADEX_{step}_STEP_OUTCOME": "success"
            for step in ("VERIFICATION_ROOT", "XCODE", "PYTHON_TEST", "PREPARE", "CATALOG", "APP", "SIMULATOR_CLEANUP")
        }
        self.runner.gates["disposable_simulator_cleanup"] = {"status": "passed", "exitCode": 0}
        self.runner._save_stage_state()
        with (
            patch.dict(os.environ, outcomes),
            patch.object(self.runner, "_validate_simulator_cleanup_receipt", return_value=None) as receipt,
            patch.object(self.runner, "_cleanup_disposable_ui_simulator") as cleanup,
            patch.object(self.runner, "_record_cache_action_outcomes"),
            patch.object(self.runner, "_source_database_integrity", return_value=None),
            patch.object(self.runner, "_evidence_completeness", return_value=None),
        ):
            self.assertEqual(self.runner._finalize(), 0)
        cleanup.assert_not_called()
        receipt.assert_called_once()
        self.assertIsNone(self.runner.first_failure)

    def test_deleting_simulator_still_present_is_not_retried(self):
        with tempfile.TemporaryDirectory() as directory:
            owner_path = Path(directory) / "ui-simulator-ownership.json"
            owner_path.write_text("owned\n", encoding="utf-8")
            identifier = "B3DFF729-23BC-4A48-91D4-6DF11BDA04F4"
            record = {"state": "deleting", "deviceIdentifier": identifier}
            inventory = {
                "devices": {
                    "com.apple.CoreSimulator.SimRuntime.iOS-27-0": [
                        {
                            "udid": identifier,
                            "name": "PikaDex Test Disposable",
                            "deviceTypeIdentifier": "com.apple.CoreSimulator.SimDeviceType.iPhone-17",
                            "state": "Shutdown",
                            "isAvailable": False,
                        }
                    ]
                }
            }
            runner = release_verification.VerificationRunner.__new__(
                release_verification.VerificationRunner
            )
            runner._requires_disposable_ui_simulator = lambda: True
            runner.ui_simulator_owner_path = owner_path
            runner.manifest = {"uiSimulatorOwnership": {"ownerToken": "owner"}}
            runner.gates = {"disposable_simulator_provision": {"status": "passed"}}
            runner._read_ui_simulator_ownership = Mock(return_value=record)
            runner._simulator_inventory = Mock(return_value=inventory)
            runner._write_ui_simulator_ownership = Mock()
            runner._verify_owned_simulator_identity = Mock()
            runner._run_simulator_command = Mock()

            with self.assertRaisesRegex(
                release_verification.GateFailure, "refusing to retry an ambiguous delete"
            ):
                runner._cleanup_disposable_ui_simulator(Path(directory) / "cleanup.log")

            runner._simulator_inventory.assert_called_once()
            runner._verify_owned_simulator_identity.assert_not_called()
            runner._run_simulator_command.assert_not_called()
            runner._write_ui_simulator_ownership.assert_not_called()
            self.assertEqual(record["state"], "deleting")

    def test_deleting_simulator_absence_completes_without_a_second_delete(self):
        with tempfile.TemporaryDirectory() as directory:
            owner_path = Path(directory) / "ui-simulator-ownership.json"
            owner_path.write_text("owned\n", encoding="utf-8")
            record = {
                "state": "deleting",
                "deviceIdentifier": "B3DFF729-23BC-4A48-91D4-6DF11BDA04F4",
            }
            runner = release_verification.VerificationRunner.__new__(
                release_verification.VerificationRunner
            )
            runner._requires_disposable_ui_simulator = lambda: True
            runner.ui_simulator_owner_path = owner_path
            runner.manifest = {"uiSimulatorOwnership": {"ownerToken": "owner"}}
            runner.gates = {"disposable_simulator_provision": {"status": "passed"}}
            runner._read_ui_simulator_ownership = Mock(return_value=record)
            runner._simulator_inventory = Mock(return_value={"devices": {}})
            runner._write_ui_simulator_ownership = Mock()
            runner._run_simulator_command = Mock()

            runner._cleanup_disposable_ui_simulator(Path(directory) / "cleanup.log")

            self.assertEqual(record["state"], "deleted")
            self.assertTrue(record.get("deletedAt"))
            runner._write_ui_simulator_ownership.assert_called_once_with(record)
            runner._run_simulator_command.assert_not_called()

    def test_simulator_cleanup_rejects_malformed_or_duplicate_inventory_as_absence(self):
        identifier = "B3DFF729-23BC-4A48-91D4-6DF11BDA04F4"
        device = {
            "udid": identifier,
            "name": "PikaDex Test Disposable",
            "deviceTypeIdentifier": "com.apple.CoreSimulator.SimDeviceType.iPhone-17",
            "state": "Shutdown",
        }
        malformed = {"devices": {"iOS-27-0": [{"udid": "not-a-uuid", "name": "broken"}]}}
        duplicate = {"devices": {"iOS-27-0": [dict(device), dict(device)]}}

        for inventory, message in (
            (malformed, "incomplete device identity"),
            (duplicate, "duplicate device identifiers"),
        ):
            with self.subTest(message=message), tempfile.TemporaryDirectory() as directory:
                owner_path = Path(directory) / "ui-simulator-ownership.json"
                owner_path.write_text("owned\n", encoding="utf-8")
                record = {"state": "deleting", "deviceIdentifier": identifier}
                runner = release_verification.VerificationRunner.__new__(
                    release_verification.VerificationRunner
                )
                runner._requires_disposable_ui_simulator = lambda: True
                runner.ui_simulator_owner_path = owner_path
                runner.manifest = {"uiSimulatorOwnership": {"ownerToken": "owner"}}
                runner.gates = {"disposable_simulator_provision": {"status": "passed"}}
                runner._read_ui_simulator_ownership = Mock(return_value=record)
                runner._simulator_inventory = Mock(return_value=inventory)
                runner._write_ui_simulator_ownership = Mock()
                runner._run_simulator_command = Mock()

                with self.assertRaisesRegex(release_verification.GateFailure, message):
                    runner._cleanup_disposable_ui_simulator(Path(directory) / "cleanup.log")

                self.assertEqual(record["state"], "deleting")
                runner._write_ui_simulator_ownership.assert_not_called()
                runner._run_simulator_command.assert_not_called()

    def test_finalize_runs_simulator_cleanup_without_replacing_app_failure(self):
        self._initialize_with_stage_state()
        self.runner.first_failure = {
            "gate": "execute_UserJourneyUITests",
            "exitCode": 2,
            "failureKind": "test_failure",
            "message": "UI assertion failed",
        }
        self.runner._save_stage_state()
        self.runner.gates["disposable_simulator_cleanup"] = {
            "status": "passed", "exitCode": 0,
        }
        self.runner._save_stage_state()
        workflow_outcomes = {
            f"PIKADEX_{step}_STEP_OUTCOME": "success"
            for step in ("VERIFICATION_ROOT", "XCODE", "PYTHON_TEST", "PREPARE", "CATALOG", "APP", "SIMULATOR_CLEANUP")
        }

        with (
            patch.dict(os.environ, workflow_outcomes),
            patch.object(self.runner, "_validate_simulator_cleanup_receipt", return_value=None) as receipt,
            patch.object(self.runner, "_cleanup_disposable_ui_simulator") as cleanup,
            patch.object(self.runner, "_record_cache_action_outcomes", return_value=None),
            patch.object(self.runner, "_source_database_integrity", return_value=None),
            patch.object(self.runner, "_evidence_completeness", return_value=None),
            patch.object(self.runner, "_release_failure_reserve", return_value=None),
        ):
            result = self.runner._finalize()

        cleanup.assert_not_called()
        receipt.assert_called_once()
        self.assertEqual(result, 2)
        self.assertEqual(self.runner.first_failure["gate"], "execute_UserJourneyUITests")

    def test_early_cleanup_admits_only_with_full_monotonic_phase(self):
        runner = ci_verification.CICatalogVerificationRunner.__new__(
            ci_verification.CICatalogVerificationRunner
        )
        with (
            patch.dict(os.environ, {"PIKADEX_SIMULATOR_CLEANUP_DEADLINE_MONOTONIC": "1720"}),
            patch.object(ci_verification.time, "monotonic", return_value=1000),
            patch.object(runner, "_cleanup_disposable_ui_simulator", return_value=None) as cleanup,
        ):
            runner._cleanup_disposable_simulator_with_deadline(Path("cleanup.log"))
        cleanup.assert_called_once()

        with (
            patch.dict(os.environ, {"PIKADEX_SIMULATOR_CLEANUP_DEADLINE_MONOTONIC": "1719"}),
            patch.object(ci_verification.time, "monotonic", return_value=1000),
            patch.object(runner, "_cleanup_disposable_ui_simulator") as cleanup,
        ):
            with self.assertRaisesRegex(release_verification.GateFailure, "full 12-minute"):
                runner._cleanup_disposable_simulator_with_deadline(Path("cleanup.log"))
        cleanup.assert_not_called()

    def test_cleanup_deadline_is_passed_to_the_dedicated_cleanup_path(self):
        runner = ci_verification.CICatalogVerificationRunner.__new__(
            ci_verification.CICatalogVerificationRunner
        )
        with (
            patch.dict(os.environ, {"PIKADEX_SIMULATOR_CLEANUP_DEADLINE_MONOTONIC": "1720"}),
            patch.object(ci_verification.time, "monotonic", return_value=1000),
            patch.object(runner, "_cleanup_disposable_ui_simulator") as cleanup,
        ):
            runner._cleanup_disposable_simulator_with_deadline(Path("cleanup.log"))
        cleanup.assert_called_once_with(
            Path("cleanup.log"), deadline_monotonic=1720.0
        )

    def test_late_cleanup_return_is_failed_without_simulator_commands(self):
        runner = ci_verification.CICatalogVerificationRunner.__new__(
            ci_verification.CICatalogVerificationRunner
        )
        clock = iter((1000.0, 1721.0))
        with (
            patch.dict(os.environ, {"PIKADEX_SIMULATOR_CLEANUP_DEADLINE_MONOTONIC": "1720"}),
            patch.object(ci_verification.time, "monotonic", side_effect=lambda: next(clock)),
            patch.object(runner, "_cleanup_disposable_ui_simulator") as cleanup,
        ):
            with self.assertRaisesRegex(release_verification.GateFailure, "completed after"):
                runner._cleanup_disposable_simulator_with_deadline(Path("cleanup.log"))
        cleanup.assert_called_once_with(Path("cleanup.log"), deadline_monotonic=1720.0)

    def test_insufficient_cleanup_window_starts_no_simulator_commands(self):
        runner = ci_verification.CICatalogVerificationRunner.__new__(
            ci_verification.CICatalogVerificationRunner
        )
        with (
            patch.dict(os.environ, {"PIKADEX_SIMULATOR_CLEANUP_DEADLINE_MONOTONIC": "1719"}),
            patch.object(ci_verification.time, "monotonic", return_value=1000),
            patch.object(runner, "_cleanup_disposable_ui_simulator") as cleanup,
        ):
            with self.assertRaises(release_verification.GateFailure):
                runner._cleanup_disposable_simulator_with_deadline(Path("cleanup.log"))
        cleanup.assert_not_called()

    def test_cleanup_stage_is_noop_only_when_run_does_not_require_disposable_simulator(self):
        runner = ci_verification.CICatalogVerificationRunner.__new__(
            ci_verification.CICatalogVerificationRunner
        )
        runner.gates = {}
        runner._load_stage_state = Mock()
        runner._requires_disposable_ui_simulator = Mock(return_value=False)
        with patch.object(runner, "_cleanup_disposable_ui_simulator") as cleanup:
            self.assertEqual(runner.run_stage("cleanup"), 0)
        runner._load_stage_state.assert_called_once()
        cleanup.assert_not_called()

    def test_cleanup_stage_does_not_hide_missing_required_gate(self):
        runner = ci_verification.CICatalogVerificationRunner.__new__(
            ci_verification.CICatalogVerificationRunner
        )
        runner.gates = {}
        runner._load_stage_state = Mock()
        runner._requires_disposable_ui_simulator = Mock(return_value=True)
        with self.assertRaisesRegex(release_verification.VerificationError, "No owned simulator cleanup"):
            runner.run_stage("cleanup")

    def test_cleanup_receipt_rejects_another_run_without_simulator_activity(self):
        runner = ci_verification.CICatalogVerificationRunner.__new__(
            ci_verification.CICatalogVerificationRunner
        )
        identifier = "B3DFF729-23BC-4A48-91D4-6DF11BDA04F4"
        owner_token = "6B2B860B-BA8C-47A9-BD4A-A6A933DA0DE1"
        current_workflow = {
            "runId": "123456789", "runAttempt": "3",
            "workflowRef": "danielbyon/PikaDex/.github/workflows/ci.yml@refs/heads/test",
            "workflowSha": "a" * 40,
        }
        runner._requires_disposable_ui_simulator = lambda: True
        runner._workflow_identity = lambda: current_workflow
        runner.root = Path("/private/tmp/current-verification")
        runner.ui_simulator_info = {"identifier": identifier}
        runner.ui_simulator_destination = f"platform=iOS Simulator,id={identifier}"
        runner.ui_simulator_owner_token = owner_token
        runner.simulator_info = {"identifier": "0D5A8C7B-8E0D-4DC5-B2B3-82D5A29A56DD"}
        runner._read_ui_simulator_ownership = Mock(return_value={
            "state": "deleted",
            "schemaVersion": 2,
            "verificationRoot": str(runner.root),
            "task": ci_verification.VERIFICATION_PURPOSE,
            "ownerToken": owner_token,
            "deviceIdentifier": identifier,
            "device": {"identifier": identifier},
            "templateSimulator": {"identifier": "2D3D4533-680A-4F59-B0EC-CE32839AFC07"},
            "workflowIdentity": {
                **current_workflow, "runId": "987654321", "runAttempt": "1",
            },
        })
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(
                release_verification.GateFailure, "missing, mismatched, or incomplete"
            ):
                runner._validate_simulator_cleanup_receipt(Path(directory) / "receipt.log")
            self.assertFalse((Path(directory) / "receipt.log").exists())

    def test_same_run_deleted_cleanup_receipt_recovers_missing_stage_identifier(self):
        self._initialize_with_stage_state()
        identifier = "B3DFF729-23BC-4A48-91D4-6DF11BDA04F4"
        owner_token = "6B2B860B-BA8C-47A9-BD4A-A6A933DA0DE1"
        self.runner.ui_simulator_info = {}
        self.runner.ui_simulator_destination = ""
        self.runner.ui_simulator_owner_token = owner_token
        self.runner.simulator_info = {"identifier": "0D5A8C7B-8E0D-4DC5-B2B3-82D5A29A56DD"}
        record = {
            "schemaVersion": 2,
            "verificationRoot": str(self.runner.root),
            "ownerToken": owner_token,
            "workflowIdentity": self.runner._workflow_identity(),
            "task": ci_verification.VERIFICATION_PURPOSE,
            "templateSimulator": {"identifier": "2D3D4533-680A-4F59-B0EC-CE32839AFC07"},
            "device": {"identifier": identifier},
            "deviceIdentifier": identifier,
            "state": "deleted",
        }
        self.runner._write_ui_simulator_ownership(record)

        self.runner._validate_simulator_cleanup_receipt(
            self.runner.evidence / "logs" / "receipt.log"
        )

        self.assertIn("validated same-run deleted simulator ownership record", (
            self.runner.evidence / "logs" / "receipt.log"
        ).read_text(encoding="utf-8"))

    def test_same_run_deleted_cleanup_receipt_rejects_conflicting_stage_identifier(self):
        self._initialize_with_stage_state()
        identifier = "B3DFF729-23BC-4A48-91D4-6DF11BDA04F4"
        owner_token = "6B2B860B-BA8C-47A9-BD4A-A6A933DA0DE1"
        self.runner.ui_simulator_info = {"identifier": "0D5A8C7B-8E0D-4DC5-B2B3-82D5A29A56DD"}
        self.runner.ui_simulator_owner_token = owner_token
        self.runner.simulator_info = {"identifier": "A617DAAF-69E0-4550-B5C7-39A8F07B62B4"}
        self.runner._write_ui_simulator_ownership({
            "schemaVersion": 2,
            "verificationRoot": str(self.runner.root),
            "ownerToken": owner_token,
            "workflowIdentity": self.runner._workflow_identity(),
            "task": ci_verification.VERIFICATION_PURPOSE,
            "templateSimulator": {"identifier": "2D3D4533-680A-4F59-B0EC-CE32839AFC07"},
            "device": {"identifier": identifier},
            "deviceIdentifier": identifier,
            "state": "deleted",
        })
        receipt = self.runner.evidence / "logs" / "receipt.log"

        with self.assertRaisesRegex(release_verification.GateFailure, "missing, mismatched, or incomplete"):
            self.runner._validate_simulator_cleanup_receipt(receipt)

        self.assertFalse(receipt.exists())

    def test_same_run_deleted_cleanup_receipt_rejects_conflicting_owner_token(self):
        self._initialize_with_stage_state()
        identifier = "B3DFF729-23BC-4A48-91D4-6DF11BDA04F4"
        owner_token = "6B2B860B-BA8C-47A9-BD4A-A6A933DA0DE1"
        self.runner.ui_simulator_info = {}
        self.runner.ui_simulator_destination = ""
        self.runner.ui_simulator_owner_token = owner_token
        self.runner.simulator_info = {"identifier": "0D5A8C7B-8E0D-4DC5-B2B3-82D5A29A56DD"}
        self.runner._write_ui_simulator_ownership({
            "schemaVersion": 2,
            "verificationRoot": str(self.runner.root),
            "ownerToken": owner_token,
            "workflowIdentity": self.runner._workflow_identity(),
            "task": ci_verification.VERIFICATION_PURPOSE,
            "templateSimulator": {"identifier": "2D3D4533-680A-4F59-B0EC-CE32839AFC07"},
            "device": {"identifier": identifier},
            "deviceIdentifier": identifier,
            "state": "deleted",
        })
        self.runner.ui_simulator_owner_token = "3A8F8C8B-1CE8-4A96-BFA7-535A379E8F91"
        receipt = self.runner.evidence / "logs" / "receipt.log"

        with self.assertRaisesRegex(release_verification.VerificationError, "does not match this verifier run"):
            self.runner._validate_simulator_cleanup_receipt(receipt)

        self.assertFalse(receipt.exists())

    def test_same_run_deleted_cleanup_receipt_rejects_missing_current_owner_token(self):
        self._initialize_with_stage_state()
        identifier = "B3DFF729-23BC-4A48-91D4-6DF11BDA04F4"
        owner_token = "6B2B860B-BA8C-47A9-BD4A-A6A933DA0DE1"
        self.runner.ui_simulator_info = {}
        self.runner.ui_simulator_destination = ""
        self.runner.ui_simulator_owner_token = owner_token
        self.runner.simulator_info = {"identifier": "0D5A8C7B-8E0D-4DC5-B2B3-82D5A29A56DD"}
        self.runner._write_ui_simulator_ownership({
            "schemaVersion": 2,
            "verificationRoot": str(self.runner.root),
            "ownerToken": owner_token,
            "workflowIdentity": self.runner._workflow_identity(),
            "task": ci_verification.VERIFICATION_PURPOSE,
            "templateSimulator": {"identifier": "2D3D4533-680A-4F59-B0EC-CE32839AFC07"},
            "device": {"identifier": identifier},
            "deviceIdentifier": identifier,
            "state": "deleted",
        })
        self.runner.ui_simulator_owner_token = None
        receipt = self.runner.evidence / "logs" / "receipt.log"

        with self.assertRaisesRegex(release_verification.VerificationError, "does not match this verifier run"):
            self.runner._validate_simulator_cleanup_receipt(receipt)

        self.assertFalse(receipt.exists())

    def test_finalizer_records_never_provisioned_cleanup_as_not_required(self):
        self._initialize_with_stage_state()
        self.runner.manifest["uiSimulatorOwnership"] = None
        self.runner.first_failure = {
            "gate": "execute_Modules", "exitCode": 1,
            "failureKind": "test_failure", "message": "failed before simulator provisioning",
        }
        self.runner._save_stage_state()
        workflow_outcomes = {
            f"PIKADEX_{step}_STEP_OUTCOME": "success"
            for step in ("VERIFICATION_ROOT", "XCODE", "PYTHON_TEST", "PREPARE", "CATALOG")
        }
        workflow_outcomes.update({
            "PIKADEX_APP_STEP_OUTCOME": "failure",
            "PIKADEX_SIMULATOR_CLEANUP_STEP_OUTCOME": "skipped",
        })
        with (
            patch.dict(os.environ, workflow_outcomes),
            patch.object(self.runner, "_cleanup_disposable_ui_simulator") as cleanup,
            patch.object(self.runner, "_run_simulator_command") as simulator_command,
            patch.object(self.runner, "_record_cache_action_outcomes", return_value=None),
            patch.object(self.runner, "_source_database_integrity", return_value=None),
            patch.object(self.runner, "_evidence_completeness", return_value=None),
            patch.object(self.runner, "_release_failure_reserve", return_value=None),
        ):
            result = self.runner._finalize()

        cleanup.assert_not_called()
        simulator_command.assert_not_called()
        self.assertEqual(result, 1)
        self.assertEqual(self.runner.first_failure["gate"], "execute_Modules")
        self.assertEqual(self.runner.first_failure["failureKind"], "test_failure")
        self.assertEqual(self.runner.gates["disposable_simulator_provision"]["status"], "not_run")
        self.assertEqual(self.runner.gates["disposable_simulator_cleanup"]["status"], "not_run")
        self.assertEqual(self.runner.manifest["simulatorCleanupDisposition"]["status"], "not_required")
        self.assertEqual(
            self.runner.manifest["simulatorCleanupDisposition"]["workflowIdentity"],
            self.runner._workflow_identity(),
        )
        self.assertEqual(self.runner.manifest["runState"], "failed")

    def test_finalizer_accepts_successful_noop_cleanup_before_provision(self):
        self._initialize_with_stage_state()
        self.runner.first_failure = {
            "gate": "execute_Modules", "exitCode": 1,
            "failureKind": "test_failure", "message": "app failed before simulator provisioning",
        }
        self.runner._save_stage_state()
        workflow_outcomes = {
            f"PIKADEX_{step}_STEP_OUTCOME": "success"
            for step in ("VERIFICATION_ROOT", "XCODE", "PYTHON_TEST", "PREPARE", "CATALOG")
        }
        workflow_outcomes.update({
            "PIKADEX_APP_STEP_OUTCOME": "failure",
            "PIKADEX_SIMULATOR_CLEANUP_STEP_OUTCOME": "success",
        })

        with (
            patch.dict(os.environ, workflow_outcomes),
            patch.object(self.runner, "_run_simulator_command") as simulator_command,
            patch.object(self.runner, "_record_cache_action_outcomes", return_value=None),
            patch.object(self.runner, "_source_database_integrity", return_value=None),
            patch.object(self.runner, "_evidence_completeness", return_value=None),
            patch.object(self.runner, "_release_failure_reserve", return_value=None),
        ):
            self.assertTrue(self.runner._gate(
                "disposable_simulator_cleanup", self.runner._cleanup_disposable_ui_simulator
            ))
            self.assertEqual(self.runner.gates["disposable_simulator_cleanup"]["status"], "passed")
            self.assertEqual(
                (self.runner.evidence / "logs/disposable_simulator_cleanup.exit").read_text(encoding="utf-8"),
                "0\n",
            )
            result = self.runner._finalize()

        simulator_command.assert_not_called()
        self.assertEqual(result, 1)
        self.assertEqual(self.runner.first_failure["gate"], "execute_Modules")
        self.assertEqual(self.runner.first_failure["failureKind"], "test_failure")
        self.assertEqual(self.runner.gates["disposable_simulator_cleanup"]["status"], "passed")
        self.assertEqual(self.runner.manifest["simulatorCleanupDisposition"]["status"], "not_required")
        self.assertIsNone(self.runner.manifest.get("uiSimulatorOwnership"))
        self.assertFalse((self.runner.evidence / "inventory/ui-simulator-ownership.json").exists())
        self.assertEqual(self.runner.manifest["runState"], "failed")

    def _write_completed_non_ui_inventories(self):
        inventory = self.runner.evidence / "inventory"
        inventory.mkdir(exist_ok=True)
        for name in ("Modules", "PokedexTests", "PokedexConcurrencyTests"):
            suite = next(suite for suite in self.runner.configuration["suites"] if suite["name"] == name)
            gate = f"enumerate_{name}"
            self.runner.gates[gate].update({"status": "passed", "exitCode": 0})
            (self.runner.evidence / "logs" / f"{gate}.exit").write_text("0\n", encoding="utf-8")
            record = {
                "suite": name,
                **{key: suite[key] for key in ("scheme", "platform", "targetName", "targetIdentifier")},
                "compiledExecutableTests": ["ExampleTests/testCase"],
                "compiledExecutableCount": 1,
                "sourceReconciliation": {"passed": True},
            }
            self.runner.suite_records[name] = dict(record)
            release_verification.atomic_json(inventory / f"{name}.json", record)
            release_verification.atomic_json(inventory / f"{name}-enumeration.json", {
                "errors": [],
                "values": [{
                    "kind": "plan", "name": name,
                    "children": [{
                        "kind": "target", "name": suite["targetName"],
                        "children": [{
                            "kind": "class", "name": "ExampleTests",
                            "children": [{"kind": "test", "name": "testCase()"}],
                        }],
                    }],
                }],
            })
        return inventory

    def test_finalizer_accepts_noop_cleanup_with_completed_pre_ui_inventories(self):
        self._initialize_with_stage_state()
        inventory = self._write_completed_non_ui_inventories()
        expected_files = {path.name: path.read_bytes() for path in inventory.iterdir()}
        failure = {
            "gate": "execute_PokedexConcurrencyTests", "exitCode": 65,
            "failureKind": "test_failure", "message": "XCTest failed before simulator provisioning",
        }
        self.runner.gates[failure["gate"]].update({
            "status": "failed", "exitCode": 65, "failureKind": "test_failure",
        })
        self.runner.first_failure = failure
        self.runner._write_manifest()
        self.runner._save_stage_state()
        workflow_outcomes = {
            f"PIKADEX_{step}_STEP_OUTCOME": "success"
            for step in ("VERIFICATION_ROOT", "XCODE", "PYTHON_TEST", "PREPARE", "CATALOG")
        }
        workflow_outcomes.update({
            "PIKADEX_APP_STEP_OUTCOME": "failure",
            "PIKADEX_SIMULATOR_CLEANUP_STEP_OUTCOME": "success",
        })

        with (
            patch.dict(os.environ, workflow_outcomes),
            patch.object(self.runner, "_run_simulator_command") as simulator_command,
            patch.object(self.runner, "_record_cache_action_outcomes", return_value=None),
            patch.object(self.runner, "_source_database_integrity", return_value=None),
            patch.object(self.runner, "_evidence_completeness", return_value=None),
            patch.object(self.runner, "_release_failure_reserve", return_value=None),
        ):
            self.assertTrue(self.runner._gate(
                "disposable_simulator_cleanup", self.runner._cleanup_disposable_ui_simulator
            ))
            self.assertEqual(self.runner.gates["disposable_simulator_cleanup"]["status"], "passed")
            result = self.runner._finalize()

        simulator_command.assert_not_called()
        self.assertEqual(result, 65)
        self.assertEqual(self.runner.first_failure, failure)
        self.assertEqual(self.runner.manifest["runState"], "failed")
        self.assertEqual(self.runner.gates["disposable_simulator_provision"]["status"], "not_run")
        self.assertEqual(self.runner.gates["disposable_simulator_cleanup"]["status"], "passed")
        self.assertEqual(self.runner.manifest["simulatorCleanupDisposition"], {
            "status": "not_required",
            "reason": "disposable simulator provision gate remained not_run",
            "workflowIdentity": self.runner._workflow_identity(),
        })
        self.assertEqual(
            (self.runner.evidence / "logs/disposable_simulator_cleanup.exit").read_text(encoding="utf-8"),
            "0\n",
        )
        self.assertEqual({path.name: path.read_bytes() for path in inventory.iterdir()}, expected_files)

    def test_never_provisioned_cleanup_rejects_unverified_suite_evidence(self):
        self._initialize_with_stage_state()
        inventory = self._write_completed_non_ui_inventories()
        self.runner.first_failure = {
            "gate": "execute_PokedexConcurrencyTests", "exitCode": 65, "failureKind": "test_failure",
        }
        self.runner.manifest["workflowStepOutcomes"] = {
            "PIKADEX_APP_STEP_OUTCOME": "failure",
            "PIKADEX_SIMULATOR_CLEANUP_STEP_OUTCOME": "skipped",
        }
        good = inventory / "Modules-enumeration.json"
        baseline = good.read_bytes()
        alternate = self.runner.evidence / "fixture-enumeration"
        alternate.write_bytes(baseline)

        for label, mutate in (
            ("wrong suite", lambda: good.write_bytes((inventory / "PokedexTests-enumeration.json").read_bytes())),
            ("malformed JSON", lambda: good.write_text("{", encoding="utf-8")),
            ("missing pair member", lambda: None),
            ("symbolic-link entry", lambda: good.symlink_to(alternate)),
            ("directory entry", good.mkdir),
        ):
            with self.subTest(label=label):
                good.unlink()
                try:
                    mutate()
                    self.assertFalse(self.runner._record_never_provisioned_cleanup())
                    self.assertNotIn("simulatorCleanupDisposition", self.runner.manifest)
                finally:
                    if good.is_dir() and not good.is_symlink():
                        good.rmdir()
                    elif good.exists() or good.is_symlink():
                        good.unlink()
                    good.write_bytes(baseline)

        receipt = self.runner.evidence / "logs/enumerate_Modules.exit"
        receipt.write_text("in_progress\n", encoding="utf-8")
        self.assertFalse(self.runner._record_never_provisioned_cleanup())
        self.assertNotIn("simulatorCleanupDisposition", self.runner.manifest)
        receipt.write_text("0\n", encoding="utf-8")

        self.runner.first_failure["gate"] = "execute_Modules"
        self.assertFalse(self.runner._record_never_provisioned_cleanup())
        self.assertNotIn("simulatorCleanupDisposition", self.runner.manifest)

    def test_never_provisioned_cleanup_refuses_unprotected_inventory_evidence(self):
        self._initialize_with_stage_state()
        inventory = self._write_completed_non_ui_inventories()
        self.runner.first_failure = {
            "gate": "execute_PokedexConcurrencyTests", "exitCode": 65, "failureKind": "test_failure",
        }
        self.runner.manifest["workflowStepOutcomes"] = {
            "PIKADEX_APP_STEP_OUTCOME": "failure",
            "PIKADEX_SIMULATOR_CLEANUP_STEP_OUTCOME": "skipped",
        }
        logs = self.runner.evidence / "logs"
        displaced = self.runner.evidence / "fixture-displaced-logs"
        logs.rename(displaced)
        logs.symlink_to(displaced, target_is_directory=True)
        try:
            with self.subTest(path="symlinked logs parent"):
                self.assertFalse(self.runner._record_never_provisioned_cleanup())
        finally:
            logs.unlink()
            displaced.rename(logs)
            self.runner.manifest.pop("simulatorCleanupDisposition", None)

        for path, write_bit in (
            (inventory, 0o020),
            (inventory / "Modules.json", 0o002),
            (logs, 0o002),
            (logs / "enumerate_Modules.exit", 0o020),
        ):
            with self.subTest(path=path.relative_to(self.runner.evidence)):
                mode = path.stat().st_mode & 0o777
                path.chmod(mode | write_bit)
                try:
                    self.assertFalse(self.runner._record_never_provisioned_cleanup())
                    self.assertNotIn("simulatorCleanupDisposition", self.runner.manifest)
                finally:
                    path.chmod(mode)
                    self.runner.manifest.pop("simulatorCleanupDisposition", None)

    def test_finalizer_does_not_write_through_a_displaced_logs_directory(self):
        self._initialize_with_stage_state()
        self.runner.first_failure = {
            "gate": "execute_PokedexConcurrencyTests", "exitCode": 65, "failureKind": "test_failure",
        }
        self.assertTrue(self.runner._gate(
            "disposable_simulator_cleanup", self.runner._cleanup_disposable_ui_simulator
        ))
        self.runner._write_manifest()
        self.runner._save_stage_state()
        logs = self.runner.evidence / "logs"
        displaced = self.root / "fixture-displaced-logs"
        logs.rename(displaced)
        logs.symlink_to(displaced, target_is_directory=True)
        before = {path.name: path.read_bytes() for path in displaced.iterdir()}
        manifest_path = self.runner.evidence / "manifest.json"
        original_manifest = manifest_path.read_bytes()

        with (
            patch.dict(os.environ, {"PIKADEX_SIMULATOR_CLEANUP_STEP_OUTCOME": "success"}),
            patch.object(self.runner, "_run_simulator_command") as simulator_command,
            patch.object(self.runner, "_source_database_integrity", return_value=None),
            patch.object(self.runner, "_evidence_completeness", return_value=None),
        ):
            result = self.runner._finalize()

        simulator_command.assert_not_called()
        self.assertEqual(
            {path.name: path.read_bytes() for path in displaced.iterdir()}, before,
            "Finalization must not rewrite logs through a symbolic link",
        )
        self.assertEqual(manifest_path.read_bytes(), original_manifest)
        self.assertEqual(result, 2)

    def test_finalizer_rejects_successful_noop_cleanup_with_missing_provision_receipt(self):
        self._initialize_with_stage_state()
        self.runner.first_failure = {
            "gate": "execute_Modules", "exitCode": 1,
            "failureKind": "test_failure", "message": "app failed before simulator provisioning",
        }
        self.runner._save_stage_state()
        workflow_outcomes = {
            f"PIKADEX_{step}_STEP_OUTCOME": "success"
            for step in ("VERIFICATION_ROOT", "XCODE", "PYTHON_TEST", "PREPARE", "CATALOG")
        }
        workflow_outcomes.update({
            "PIKADEX_APP_STEP_OUTCOME": "failure",
            "PIKADEX_SIMULATOR_CLEANUP_STEP_OUTCOME": "success",
        })

        with (
            patch.dict(os.environ, workflow_outcomes),
            patch.object(self.runner, "_run_simulator_command") as simulator_command,
            patch.object(self.runner, "_record_cache_action_outcomes", return_value=None),
            patch.object(self.runner, "_source_database_integrity", return_value=None),
            patch.object(self.runner, "_evidence_completeness", return_value=None),
            patch.object(self.runner, "_release_failure_reserve", return_value=None),
        ):
            self.assertTrue(self.runner._gate(
                "disposable_simulator_cleanup", self.runner._cleanup_disposable_ui_simulator
            ))
            (self.runner.evidence / "logs/disposable_simulator_provision.exit").unlink()
            result = self.runner._finalize()

        simulator_command.assert_not_called()
        self.assertEqual(result, 1)
        self.assertEqual(self.runner.first_failure["gate"], "execute_Modules")
        self.assertNotIn("simulatorCleanupDisposition", self.runner.manifest)
        self.assertEqual(self.runner.gates["disposable_simulator_cleanup"]["status"], "failed")
        self.assertEqual(
            self.runner.gates["disposable_simulator_cleanup"]["failureKind"], "simulator_cleanup_unverified"
        )

    def test_finalizer_does_not_infer_no_provision_from_missing_owner_evidence(self):
        self._initialize_with_stage_state()
        self.runner.first_failure = {
            "gate": "execute_Modules", "exitCode": 1,
            "failureKind": "test_failure", "message": "ambiguous provision evidence",
        }
        self.runner.gates["disposable_simulator_provision"] = {"status": "not_run"}
        self.runner._save_stage_state()
        workflow_outcomes = {
            f"PIKADEX_{step}_STEP_OUTCOME": "success"
            for step in ("VERIFICATION_ROOT", "XCODE", "PYTHON_TEST", "PREPARE", "CATALOG")
        }
        workflow_outcomes.update({
            "PIKADEX_APP_STEP_OUTCOME": "failure",
            "PIKADEX_SIMULATOR_CLEANUP_STEP_OUTCOME": "skipped",
        })
        with (
            patch.dict(os.environ, workflow_outcomes),
            patch.object(self.runner, "_cleanup_disposable_ui_simulator") as cleanup,
            patch.object(self.runner, "_record_cache_action_outcomes", return_value=None),
            patch.object(self.runner, "_source_database_integrity", return_value=None),
            patch.object(self.runner, "_evidence_completeness", return_value=None),
            patch.object(self.runner, "_release_failure_reserve", return_value=None),
        ):
            result = self.runner._finalize()

        cleanup.assert_not_called()
        self.assertEqual(result, 1)
        self.assertEqual(self.runner.first_failure["gate"], "execute_Modules")
        self.assertNotIn("simulatorCleanupDisposition", self.runner.manifest)
        self.assertEqual(self.runner.gates["disposable_simulator_cleanup"]["status"], "failed")
        self.assertEqual(self.runner.gates["disposable_simulator_cleanup"]["failureKind"], "simulator_cleanup_not_admitted")

    def test_no_provision_disposition_rejects_conflicting_cleanup_workflow_outcome(self):
        self._initialize_with_stage_state()
        self.runner.first_failure = {
            "gate": "execute_Modules", "exitCode": 1,
            "failureKind": "test_failure", "message": "app execution failed before provisioning",
        }
        self.runner.manifest["workflowStepOutcomes"] = {
            "PIKADEX_APP_STEP_OUTCOME": "failure",
            "PIKADEX_SIMULATOR_CLEANUP_STEP_OUTCOME": "success",
        }

        self.assertFalse(self.runner._record_never_provisioned_cleanup())
        self.assertNotIn("simulatorCleanupDisposition", self.runner.manifest)

    def test_no_provision_disposition_rejects_inventory_content(self):
        self._initialize_with_stage_state()
        self.runner.first_failure = {
            "gate": "execute_Modules", "exitCode": 1,
            "failureKind": "test_failure", "message": "app execution failed before provisioning",
        }
        self.runner.manifest["workflowStepOutcomes"] = {
            "PIKADEX_APP_STEP_OUTCOME": "failure",
            "PIKADEX_SIMULATOR_CLEANUP_STEP_OUTCOME": "skipped",
        }
        inventory = self.runner.evidence / "inventory"
        inventory.mkdir(exist_ok=True)
        (inventory / "unrelated.json").write_text("unclassified evidence\n", encoding="utf-8")

        self.assertFalse(self.runner._record_never_provisioned_cleanup())
        self.assertNotIn("simulatorCleanupDisposition", self.runner.manifest)

    def test_no_provision_disposition_rejects_dangling_inventory_symlink(self):
        self._initialize_with_stage_state()
        self.runner.first_failure = {
            "gate": "execute_Modules", "exitCode": 1,
            "failureKind": "test_failure", "message": "app execution failed before provisioning",
        }
        self.runner.manifest["workflowStepOutcomes"] = {
            "PIKADEX_APP_STEP_OUTCOME": "failure",
            "PIKADEX_SIMULATOR_CLEANUP_STEP_OUTCOME": "skipped",
        }
        inventory = self.runner.evidence / "inventory"
        inventory.symlink_to(self.runner.evidence / "missing-inventory", target_is_directory=True)

        self.assertFalse(self.runner._record_never_provisioned_cleanup())
        self.assertNotIn("simulatorCleanupDisposition", self.runner.manifest)

    def test_no_provision_disposition_rejects_nonempty_ownership_pointer(self):
        self._initialize_with_stage_state()
        self.runner.first_failure = {
            "gate": "execute_Modules", "exitCode": 1,
            "failureKind": "test_failure", "message": "app execution failed before provisioning",
        }
        self.runner.manifest["workflowStepOutcomes"] = {
            "PIKADEX_APP_STEP_OUTCOME": "failure",
            "PIKADEX_SIMULATOR_CLEANUP_STEP_OUTCOME": "skipped",
        }
        self.runner.manifest["uiSimulatorOwnership"] = {
            "state": "creating", "deviceIdentifier": None,
        }

        self.assertFalse(self.runner._record_never_provisioned_cleanup())
        self.assertNotIn("simulatorCleanupDisposition", self.runner.manifest)

    def test_no_provision_disposition_rejects_missing_persisted_gate_record(self):
        self._initialize_with_stage_state()
        self.runner.first_failure = {
            "gate": "execute_Modules", "exitCode": 1,
            "failureKind": "test_failure", "message": "app execution failed before provisioning",
        }
        self.runner.manifest["workflowStepOutcomes"] = {
            "PIKADEX_APP_STEP_OUTCOME": "failure",
            "PIKADEX_SIMULATOR_CLEANUP_STEP_OUTCOME": "skipped",
        }
        self.runner.manifest["gates"].pop("disposable_simulator_provision")

        self.assertFalse(self.runner._record_never_provisioned_cleanup())
        self.assertNotIn("simulatorCleanupDisposition", self.runner.manifest)

    def test_finalizer_fails_late_cleanup_without_retrying_simulator_commands(self):
        self._initialize_with_stage_state()
        self.runner.gates["disposable_simulator_provision"].update({
            "status": "passed", "exitCode": 0, "failureKind": None,
        })
        self.runner.manifest["uiSimulatorOwnership"] = {
            "path": "inventory/ui-simulator-ownership.json",
            "ownerToken": "owner-token", "state": "created",
            "deviceIdentifier": "B3DFF729-23BC-4A48-91D4-6DF11BDA04F4",
        }
        self.runner.first_failure = {
            "gate": "execute_Modules",
            "exitCode": 1,
            "failureKind": "test_failure",
            "message": "canonical app test failed before cleanup admission",
        }
        self.runner._save_stage_state()
        workflow_outcomes = {
            f"PIKADEX_{step}_STEP_OUTCOME": "success"
            for step in ("VERIFICATION_ROOT", "XCODE", "PYTHON_TEST", "PREPARE", "CATALOG", "APP")
        }
        workflow_outcomes["PIKADEX_APP_STEP_OUTCOME"] = "failure"
        workflow_outcomes["PIKADEX_SIMULATOR_CLEANUP_STEP_OUTCOME"] = "skipped"

        evidence = Mock(return_value=None)
        with (
            patch.dict(os.environ, workflow_outcomes),
            patch.object(self.runner, "_cleanup_disposable_ui_simulator") as cleanup,
            patch.object(self.runner, "_run_simulator_command") as simulator_command,
            patch.object(self.runner, "_record_cache_action_outcomes", return_value=None),
            patch.object(self.runner, "_source_database_integrity", return_value=None),
            patch.object(self.runner, "_evidence_completeness", evidence),
            patch.object(self.runner, "_release_failure_reserve", return_value=None),
        ):
            result = self.runner._finalize()

        cleanup.assert_not_called()
        simulator_command.assert_not_called()
        evidence.assert_called_once()
        self.assertEqual(result, 1)
        self.assertEqual(self.runner.first_failure["gate"], "execute_Modules")
        self.assertEqual(self.runner.first_failure["failureKind"], "test_failure")
        self.assertEqual(
            self.runner.manifest["workflowStepOutcomes"]["PIKADEX_APP_STEP_OUTCOME"],
            "failure",
        )
        self.assertEqual(self.runner.gates["disposable_simulator_cleanup"]["status"], "failed")
        self.assertEqual(
            self.runner.gates["disposable_simulator_cleanup"]["failureKind"],
            "simulator_cleanup_not_admitted",
        )
        self.assertEqual(self.runner.manifest["runState"], "failed")

    def test_finalizer_rejects_deleted_receipt_when_cleanup_step_failed(self):
        self._initialize_with_stage_state()
        self.runner.gates["disposable_simulator_cleanup"] = {"status": "passed", "exitCode": 0}
        self.runner._save_stage_state()
        workflow_outcomes = {
            f"PIKADEX_{step}_STEP_OUTCOME": "success"
            for step in ("VERIFICATION_ROOT", "XCODE", "PYTHON_TEST", "PREPARE", "CATALOG", "APP")
        }
        workflow_outcomes["PIKADEX_SIMULATOR_CLEANUP_STEP_OUTCOME"] = "failure"
        with (
            patch.dict(os.environ, workflow_outcomes),
            patch.object(self.runner, "_validate_simulator_cleanup_receipt") as receipt,
            patch.object(self.runner, "_cleanup_disposable_ui_simulator") as cleanup,
            patch.object(self.runner, "_run_simulator_command") as simulator_command,
            patch.object(self.runner, "_record_cache_action_outcomes", return_value=None),
            patch.object(self.runner, "_source_database_integrity", return_value=None),
            patch.object(self.runner, "_evidence_completeness", return_value=None),
            patch.object(self.runner, "_release_failure_reserve", return_value=None),
        ):
            result = self.runner._finalize()

        receipt.assert_not_called()
        cleanup.assert_not_called()
        simulator_command.assert_not_called()
        self.assertEqual(result, 2)
        self.assertEqual(self.runner.gates["disposable_simulator_cleanup"]["status"], "failed")
        self.assertEqual(self.runner.gates["disposable_simulator_cleanup"]["failureKind"], "simulator_cleanup_unverified")
        self.assertEqual(self.runner.manifest["runState"], "failed")

    def test_unverified_simulator_cleanup_keeps_final_manifest_failed(self):
        self._initialize_with_stage_state()
        workflow_outcomes = {
            f"PIKADEX_{step}_STEP_OUTCOME": "success"
            for step in ("VERIFICATION_ROOT", "XCODE", "PYTHON_TEST", "PREPARE", "CATALOG", "APP")
        }
        workflow_outcomes["PIKADEX_SIMULATOR_CLEANUP_STEP_OUTCOME"] = "failure"
        self.runner.gates["disposable_simulator_cleanup"] = {
            "status": "failed", "exitCode": 2, "failureKind": "simulator_cleanup_ambiguous",
            "failure": "simulator deletion remains ambiguous",
        }
        self.runner.first_failure = {
            "gate": "disposable_simulator_cleanup", "exitCode": 2,
            "failureKind": "simulator_cleanup_ambiguous",
            "message": "simulator deletion remains ambiguous",
        }
        self.runner._save_stage_state()

        with (
            patch.dict(os.environ, workflow_outcomes),
            patch.object(self.runner, "_cleanup_disposable_ui_simulator") as cleanup,
            patch.object(self.runner, "_record_cache_action_outcomes"),
            patch.object(self.runner, "_source_database_integrity", return_value=None),
            patch.object(self.runner, "_evidence_completeness", return_value=None),
            patch.object(self.runner, "_release_failure_reserve", return_value=None),
        ):
            result = self.runner._finalize()

        cleanup.assert_not_called()
        self.assertEqual(result, 2)
        self.assertEqual(self.runner.gates["disposable_simulator_cleanup"]["status"], "failed")
        self.assertEqual(self.runner.first_failure["gate"], "disposable_simulator_cleanup")
        self.assertEqual(self.runner.manifest["runState"], "failed")

    def test_app_stage_rejects_missing_catalog_prerequisite_gate_without_running_build(self):
        self._initialize_with_stage_state()
        self._mark_catalog_prerequisites_passed()
        self.runner.gates.pop("catalog_verify")
        self._write_matching_handoff_marker()
        self.runner._save_stage_state()

        with patch.object(self.runner, "_app_build") as app_build:
            result = self.runner._app()

        app_build.assert_not_called()
        self.assertEqual(result, 2)
        self.assertEqual(self.runner.first_failure["gate"], "stage_handoff_validation")
        self.assertEqual(self.runner.first_failure["failureKind"], "incomplete")
        self.assertEqual(self.runner.gates["stage_handoff_validation"]["status"], "failed")
        self.assertEqual(self.runner.gates["pokedex_build"]["status"], "not_run")

    def test_app_stage_rejects_inconsistent_catalog_prerequisite_gate_without_running_build(self):
        self._initialize_with_stage_state()
        self._mark_catalog_prerequisites_passed()
        self.runner.gates["catalog_verify"]["exitCode"] = 3
        self._write_matching_handoff_marker()
        self.runner._save_stage_state()

        with patch.object(self.runner, "_app_build") as app_build:
            result = self.runner._app()

        app_build.assert_not_called()
        self.assertEqual(result, 2)
        self.assertEqual(self.runner.first_failure["gate"], "stage_handoff_validation")
        self.assertEqual(self.runner.first_failure["failureKind"], "candidate_binding")
        self.assertEqual(self.runner.gates["stage_handoff_validation"]["status"], "failed")
        self.assertEqual(self.runner.gates["pokedex_build"]["status"], "not_run")

    def test_stage_handoff_round_trip_binds_source_locks_fingerprint_and_candidate(self):
        self._initialize_with_stage_state()
        log, key, digest, source_snapshot, lock_snapshot, handoff = self._write_valid_stage_handoff()
        original_toolchain = (self.runner.evidence / "toolchain.json").read_bytes()
        self.assertEqual(handoff["candidateDatabase"]["sha256"], digest)
        self.assertEqual(handoff["catalogFingerprint"]["key"], key)
        self.assertEqual(handoff["workflow"], self.runner._workflow_identity())
        self.assertEqual(handoff["workflow"]["workflowSha"], os.environ["GITHUB_WORKFLOW_SHA"])
        self.assertEqual(handoff["workflow"]["workflowRef"], os.environ["GITHUB_WORKFLOW_REF"])
        self.assertEqual(
            set(handoff["catalogPrerequisiteGates"]),
            set(ci_verification.CATALOG_PREREQUISITE_GATES),
        )

        def resolve_simulator(_log):
            self.runner.simulator_info = handoff["simulator"]
            self.runner.simulator_destination = handoff["simulatorDestination"]

        with (
            patch.object(self.runner, "_repository_state", return_value=handoff["repository"]),
            patch.object(ci_verification.catalog_cache, "build_catalog_fingerprint", return_value={"key": key}),
            patch.object(self.runner, "_observe_toolchain", return_value=self._toolchain_values()),
            patch.object(self.runner, "_snapshot_source_database", return_value=source_snapshot),
            patch.object(self.runner, "_lock_snapshot", return_value=lock_snapshot),
            patch.object(self.runner, "_resolve_simulator", side_effect=resolve_simulator),
            patch.object(self.runner, "_require_candidate_closed", return_value=None),
        ):
            self.runner._validate_stage_handoff(log)

        self.assertEqual(self.runner.stage_handoff["candidateDatabase"]["sha256"], digest)
        self.assertEqual((self.runner.evidence / "toolchain.json").read_bytes(), original_toolchain)
        self.assertEqual(
            json.loads((self.runner.evidence / "toolchain-stage-two.json").read_text()),
            self._toolchain_values(),
        )

    def test_stage_two_toolchain_drift_blocks_app_and_preserves_both_observations(self):
        self._initialize_with_stage_state()
        _log, _key, _digest, source_snapshot, lock_snapshot, handoff = self._write_valid_stage_handoff()
        original_path = self.runner.evidence / "toolchain.json"
        original_toolchain = original_path.read_bytes()
        changed_toolchain = self._toolchain_values()
        changed_toolchain["macOSBuild"] = "26A999"

        with (
            patch.object(self.runner, "_repository_state", return_value=handoff["repository"]),
            patch.object(ci_verification.catalog_cache, "build_catalog_fingerprint", return_value={"key": "changed-key"}),
            patch.object(self.runner, "_observe_toolchain", return_value=changed_toolchain),
            patch.object(self.runner, "_snapshot_source_database", return_value=source_snapshot),
            patch.object(self.runner, "_lock_snapshot", return_value=lock_snapshot),
            patch.object(self.runner, "_require_candidate_closed", return_value=None),
            patch.object(self.runner, "_app_build") as app_build,
        ):
            result = self.runner._app()

        app_build.assert_not_called()
        self.assertEqual(result, 2)
        self.assertEqual(self.runner.first_failure["gate"], "stage_handoff_validation")
        self.assertEqual(self.runner.first_failure["failureKind"], "candidate_binding")
        self.assertEqual(self.runner.gates["pokedex_build"]["status"], "not_run")
        self.assertEqual(original_path.read_bytes(), original_toolchain)
        self.assertEqual(
            json.loads((self.runner.evidence / "toolchain-stage-two.json").read_text()),
            changed_toolchain,
        )

    def test_stage_handoff_requires_workflow_definition_identity(self):
        self._initialize_with_stage_state()
        log, _key, _digest, _source_snapshot, _lock_snapshot, _handoff = self._write_valid_stage_handoff()

        with patch.dict(os.environ, {"GITHUB_WORKFLOW_SHA": ""}):
            with self.assertRaises(release_verification.GateFailure) as failure:
                self.runner._write_stage_handoff(log)

        self.assertEqual(failure.exception.failure_kind, "incomplete")

    def test_app_stage_rejects_changed_workflow_definition_before_build(self):
        self._initialize_with_stage_state()
        _log, _key, _digest, _source, _lock, handoff = self._write_valid_stage_handoff()
        handoff["workflow"]["workflowSha"] = "b" * 40
        (self.runner.evidence / "stage-handoff.json").write_text(
            json.dumps(handoff),
            encoding="utf-8",
        )

        with patch.object(self.runner, "_app_build") as app_build:
            result = self.runner._app()

        app_build.assert_not_called()
        self.assertEqual(result, 2)
        self.assertEqual(self.runner.first_failure["gate"], "stage_handoff_validation")
        self.assertEqual(self.runner.first_failure["failureKind"], "candidate_binding")
        self.assertEqual(self.runner.gates["pokedex_build"]["status"], "not_run")

    def test_app_stage_rejects_candidate_sidecar_without_changing_database_digest(self):
        self._initialize_with_stage_state()
        _log, _key, digest, source_snapshot, lock_snapshot, handoff = self._write_valid_stage_handoff()
        sidecar = Path(f"{self.runner.candidate}-wal")
        sidecar.write_bytes(b"sidecar")
        self.assertEqual(release_verification.sha256_file(self.runner.candidate), digest)

        with (
            patch.object(self.runner, "_repository_state", return_value=handoff["repository"]),
            patch.object(ci_verification.catalog_cache, "build_catalog_fingerprint", return_value={"key": self.runner.cache_fingerprint["key"]}),
            patch.object(self.runner, "_observe_toolchain", return_value=self._toolchain_values()),
            patch.object(self.runner, "_snapshot_source_database", return_value=source_snapshot),
            patch.object(self.runner, "_lock_snapshot", return_value=lock_snapshot),
            patch.object(self.runner, "_resolve_simulator", return_value=None),
            patch.object(self.runner, "_app_build") as app_build,
        ):
            result = self.runner._app()

        app_build.assert_not_called()
        self.assertEqual(result, 2)
        self.assertEqual(self.runner.first_failure["gate"], "stage_handoff_validation")
        self.assertEqual(self.runner.first_failure["failureKind"], "candidate_binding")
        self.assertEqual(release_verification.sha256_file(self.runner.candidate), digest)
        self.assertTrue(sidecar.is_file())

    def test_app_stage_rejects_same_bytes_at_a_different_candidate_file_identity(self):
        self._initialize_with_stage_state()
        _log, _key, digest, source_snapshot, lock_snapshot, handoff = self._write_valid_stage_handoff()
        original_identity = handoff["candidateDatabase"]["fileIdentity"]
        replacement = Path(f"{self.runner.candidate}.replacement")
        replacement.write_bytes(self.runner.candidate.read_bytes())
        self.assertEqual(release_verification.sha256_file(replacement), digest)
        self.assertNotEqual(replacement.stat().st_ino, original_identity["inode"])
        replacement.replace(self.runner.candidate)

        with (
            patch.object(self.runner, "_repository_state", return_value=handoff["repository"]),
            patch.object(
                ci_verification.catalog_cache,
                "build_catalog_fingerprint",
                return_value={"key": self.runner.cache_fingerprint["key"]},
            ),
            patch.object(self.runner, "_observe_toolchain", return_value=self._toolchain_values()),
            patch.object(self.runner, "_snapshot_source_database", return_value=source_snapshot),
            patch.object(self.runner, "_lock_snapshot", return_value=lock_snapshot),
            patch.object(self.runner, "_resolve_simulator", return_value=None),
            patch.object(self.runner, "_require_candidate_closed", return_value=None),
            patch.object(self.runner, "_app_build") as app_build,
        ):
            result = self.runner._app()

        app_build.assert_not_called()
        self.assertEqual(result, 2)
        self.assertEqual(self.runner.first_failure["gate"], "stage_handoff_validation")
        self.assertEqual(self.runner.first_failure["failureKind"], "candidate_binding")
        self.assertEqual(release_verification.sha256_file(self.runner.candidate), digest)

    def test_candidate_open_by_process_blocks_binding(self):
        with patch.object(ci_verification.subprocess, "run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = "12345\n"
            run.return_value.stderr = ""
            with self.assertRaises(release_verification.GateFailure) as failure:
                self.runner._require_candidate_closed()

        self.assertEqual(failure.exception.failure_kind, "candidate_binding")
        run.assert_called_once_with(
            ["/usr/sbin/lsof", "-t", str(self.runner.candidate)],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_stage_handoff_rejects_a_different_run_before_candidate_use(self):
        self._initialize_with_stage_state()
        handoff = {
            "schemaVersion": ci_verification.STAGE_HANDOFF_SCHEMA_VERSION,
            "task": ci_verification.VERIFICATION_PURPOSE,
            "workflow": {"runId": "another-run", "runAttempt": "1"},
        }
        (self.runner.evidence / "stage-handoff.json").write_text(json.dumps(handoff), encoding="utf-8")

        with self.assertRaises(release_verification.GateFailure) as failure:
            self.runner._validate_stage_handoff(self.runner.evidence / "logs" / "app.log")
        self.assertEqual(failure.exception.failure_kind, "candidate_binding")


if __name__ == "__main__":
    unittest.main()
