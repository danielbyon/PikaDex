#!/usr/bin/env python3
"""Fail-closed guard for the job-start-relative CI workload budget."""

from __future__ import annotations

import argparse
import json
import math
import os
import signal
import sys
import subprocess
import tempfile
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

WORKLOAD_SECONDS = 150 * 60
EVIDENCE_SECONDS = 10 * 60
CLOCK_SKEW_SECONDS = 15
# Guard steps have a one-minute hard timeout; reserve that maximum duration
# plus a 15-second timestamp/dispatch margin before starting each workload.
GUARD_SECONDS = 75
API = "https://api.github.com/repos/danielbyon/PikaDex/actions/runs/{run}/attempts/{attempt}/jobs?per_page=100"
JOB_CONTEXT_ENV = "PIKADEX_JOB_CONTEXT_JSON"
GROUP_DRAIN_SECONDS = 1.0
GROUP_KILL_WAIT_SECONDS = 2.0
PROCESS_GROUP_LOOKUP_TIMEOUT_SECONDS = 5.0
MAX_SUPERVISED_PROCESS_GROUPS = 2
MAX_CLEANUP_PASSES = 2
FINAL_CLEANUP_MEMBERSHIP_CHECKS = MAX_SUPERVISED_PROCESS_GROUPS


class ProcessGroupLookupFailure(RuntimeError):
    """A privacy-safe category for an unusable process-group snapshot."""

    def __init__(self, category: str) -> None:
        if category not in {"timeout", "launch_or_exit", "malformed_output"}:
            raise ValueError("unsupported process-group lookup failure category")
        self.category = category
        super().__init__(f"process-group lookup {category}")


def supervisor_cleanup_reserve_seconds(
    terminate_grace_seconds: float = 5.0,
) -> float:
    """Bound both cleanup attempts, including their slowest identity checks."""
    group_lookups = MAX_SUPERVISED_PROCESS_GROUPS * PROCESS_GROUP_LOOKUP_TIMEOUT_SECONDS
    # A grace/kill polling condition can overrun its window by one full lookup
    # pass. The finalizer may make one bounded retry after a cleanup error.
    one_pass = (
        group_lookups
        + terminate_grace_seconds + group_lookups
        + group_lookups
        + GROUP_KILL_WAIT_SECONDS + group_lookups
        + group_lookups
        + GROUP_DRAIN_SECONDS
    )
    # If the first cleanup attempt fails, the supervisor's finally block
    # performs one fresh membership pass before its single retry.
    return (
        MAX_CLEANUP_PASSES * one_pass
        + FINAL_CLEANUP_MEMBERSHIP_CHECKS * PROCESS_GROUP_LOOKUP_TIMEOUT_SECONDS
    )


SUPERVISOR_CLEANUP_RESERVE_SECONDS = supervisor_cleanup_reserve_seconds()


def remaining_minutes(
    jobs: list[dict], identity: dict, now: datetime, minimum_minutes: int = 0,
) -> int:
    if minimum_minutes < 0:
        raise ValueError("minimum cleanup time must not be negative")
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("runner timestamp must include timezone")
    job = bound_job(jobs, identity)
    started = parse_start(job, identity)
    elapsed = (now.astimezone(timezone.utc) - started).total_seconds()
    if elapsed < -CLOCK_SKEW_SECONDS:
        raise ValueError("runner clock precedes GitHub job start")
    remaining = WORKLOAD_SECONDS - max(0, elapsed) - GUARD_SECONDS
    minutes = positive_minutes(remaining, "workload deadline reached")
    if minimum_minutes and minutes < minimum_minutes:
        raise ValueError("insufficient workload time for the bounded cleanup phase")
    return minutes


def workload_guard_minutes(
    jobs: list[dict], identity: dict, now: datetime, *,
    minimum_minutes: int = 0, maximum_minutes: int | None = None,
) -> int:
    """Apply the workflow's admission floor and step cap to job-start time."""
    if maximum_minutes is not None and maximum_minutes < 1:
        raise ValueError("maximum workload minutes must be positive")
    minutes = remaining_minutes(jobs, identity, now, minimum_minutes)
    return min(minutes, maximum_minutes) if maximum_minutes is not None else minutes


def remaining_evidence_minutes(
    jobs: list[dict],
    identity: dict,
    now: datetime,
    reserve_minutes: int = 0,
) -> int:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("runner timestamp must include timezone")
    if reserve_minutes < 0:
        raise ValueError("reserve-minutes must not be negative")
    job = bound_job(jobs, identity)
    started = parse_start(job, identity)
    elapsed = (now.astimezone(timezone.utc) - started).total_seconds()
    if elapsed < -CLOCK_SKEW_SECONDS:
        raise ValueError("runner clock precedes GitHub job start")
    remaining = (
        WORKLOAD_SECONDS + EVIDENCE_SECONDS - max(0, elapsed)
        - GUARD_SECONDS - reserve_minutes * 60
    )
    return positive_minutes(remaining, "evidence deadline reached")


def bound_job(jobs: list[dict], identity: dict) -> dict:
    matches = [job for job in jobs if job.get("name") == "macos"]
    if len(matches) != 1:
        raise ValueError("expected exactly one macos job")
    job = matches[0]
    for field in ("run_id", "run_attempt", "head_sha"):
        if str(job.get(field, "")) != str(identity[field]):
            raise ValueError(f"job identity mismatch: {field}")
    expected_id = identity.get("job_id")
    if expected_id is not None and str(job.get("id", "")) != str(expected_id):
        raise ValueError("job identity mismatch: id")
    return job


def parse_start(job: dict, identity: dict) -> datetime:
    value = job.get("started_at")
    if not isinstance(value, str) or not value:
        raise ValueError("job start timestamp is missing or malformed")
    try:
        started = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError("job start timestamp is malformed") from error
    if started.tzinfo is None:
        raise ValueError("timestamps must include timezone")
    expected_start = identity.get("started_at")
    if expected_start is not None and expected_start != job.get("started_at"):
        raise ValueError("job start timestamp changed")
    return started.astimezone(timezone.utc)


def job_context_identity(context: dict, environment: dict, event_payload: dict | None) -> tuple[dict, dict]:
    """Validate the initial Jobs API receipt against this exact workflow attempt."""
    required = {
        "schemaVersion", "repository", "runId", "runAttempt", "jobId", "jobName",
        "jobHeadSha", "eventSha", "workflowSha", "workflowName", "startedAt",
    }
    if not isinstance(context, dict) or set(context) != required or context.get("schemaVersion") != 1:
        raise ValueError("job context is incomplete or malformed")
    repo = environment.get("GITHUB_REPOSITORY")
    run_id = environment.get("GITHUB_RUN_ID")
    attempt = environment.get("GITHUB_RUN_ATTEMPT")
    event_sha = environment.get("GITHUB_SHA")
    workflow_sha = environment.get("GITHUB_WORKFLOW_SHA")
    workflow_name = environment.get("GITHUB_WORKFLOW")
    if (not repo or context["repository"] != repo or context["repository"] != "danielbyon/PikaDex"
            or not run_id or context["runId"] != run_id
            or not attempt or context["runAttempt"] != attempt
            or not event_sha or context["eventSha"] != event_sha
            or not workflow_sha or context["workflowSha"] != workflow_sha
            or not workflow_name or context["workflowName"] != workflow_name
            or context["jobName"] != "macos"):
        raise ValueError("job context does not match this workflow event")
    if not isinstance(context["jobId"], str) or not context["jobId"].isdigit():
        raise ValueError("job context id is malformed")
    for field in ("jobHeadSha", "eventSha", "workflowSha"):
        value = context[field]
        if not isinstance(value, str) or len(value) != 40 or any(c not in "0123456789abcdef" for c in value):
            raise ValueError(f"job context {field} is malformed")
    event_name = environment.get("GITHUB_EVENT_NAME")
    expected_head = expected_job_head_sha(event_name, event_sha, event_payload)
    if context["jobHeadSha"] != expected_head:
        raise ValueError("job context head SHA does not match the event")
    job = {"id": context["jobId"], "name": context["jobName"], "run_id": run_id,
           "run_attempt": attempt, "head_sha": context["jobHeadSha"],
           "started_at": context["startedAt"]}
    identity = {"run_id": run_id, "run_attempt": attempt, "head_sha": context["jobHeadSha"],
                "job_id": context["jobId"], "started_at": context["startedAt"]}
    parse_start(job, identity)
    for env_name, value in (("PIKADEX_JOB_ID", context["jobId"]),
                            ("PIKADEX_JOB_HEAD_SHA", context["jobHeadSha"]),
                            ("PIKADEX_JOB_STARTED_AT", context["startedAt"])):
        if environment.get(env_name) != value:
            raise ValueError(f"job context disagrees with {env_name}")
    return identity, job


def job_context_from_environment() -> tuple[dict, dict]:
    raw = os.environ.get(JOB_CONTEXT_ENV)
    if not raw:
        raise ValueError("validated job context is missing")
    context = json.loads(raw)
    event_payload = None
    if os.environ.get("GITHUB_EVENT_NAME") == "pull_request":
        event_path = os.environ.get("GITHUB_EVENT_PATH")
        if not event_path:
            raise ValueError("pull request event payload is missing")
        with open(event_path, encoding="utf-8") as event_file:
            event_payload = json.load(event_file)
    return job_context_identity(context, os.environ, event_payload)


def positive_minutes(remaining: float, error: str) -> int:
    minutes = math.floor(remaining / 60)
    if minutes < 1:
        raise TimeoutError(error)
    return minutes


def expected_job_head_sha(event_name: str, workflow_sha: str, event_payload: dict | None = None) -> str:
    """Resolve the commit SHA reported by Actions Jobs for this event."""
    if event_name != "pull_request":
        return workflow_sha
    if not isinstance(event_payload, dict):
        raise ValueError("pull request event payload is missing")
    try:
        head_sha = event_payload["pull_request"]["head"]["sha"]
    except (KeyError, TypeError) as error:
        raise ValueError("pull request head SHA is missing") from error
    if not isinstance(head_sha, str) or len(head_sha) != 40 or any(c not in "0123456789abcdef" for c in head_sha):
        raise ValueError("pull request head SHA is malformed")
    return head_sha


def monotonic_workload_deadline(
    job_started_at: str,
    now_wall: datetime,
    now_monotonic: float,
) -> float:
    started = parse_start({"started_at": job_started_at}, {})
    if now_wall.tzinfo is None:
        raise ValueError("runner timestamp must include timezone")
    elapsed = (now_wall.astimezone(timezone.utc) - started).total_seconds()
    if elapsed < -CLOCK_SKEW_SECONDS:
        raise ValueError("runner clock precedes GitHub job start")
    remaining = WORKLOAD_SECONDS - max(0, elapsed) - GUARD_SECONDS
    if remaining <= 0:
        raise TimeoutError("workload deadline reached")
    return now_monotonic + remaining


def supervisor_workload_deadline(
    job_started_at: str,
    now_wall: datetime,
    now_monotonic: float,
    scheduled_step_deadline: float,
) -> float:
    """Stop early enough to finish owned-group cleanup before either cutoff."""
    if not math.isfinite(now_monotonic) or not math.isfinite(scheduled_step_deadline):
        raise ValueError("app-step monotonic deadline is malformed")
    job_deadline = monotonic_workload_deadline(
        job_started_at, now_wall, now_monotonic
    )
    cleanup_deadline = scheduled_step_deadline - SUPERVISOR_CLEANUP_RESERVE_SECONDS
    deadline = min(job_deadline, cleanup_deadline)
    if deadline <= now_monotonic:
        raise TimeoutError("insufficient app-step budget for supervisor cleanup reserve")
    return deadline


def active_process_group_members(process_group_id: int) -> list[int] | None:
    try:
        result = subprocess.run(
            ["ps", "-Ao", "pid=,pgid=,stat="],
            check=True,
            capture_output=True,
            text=True,
            timeout=PROCESS_GROUP_LOOKUP_TIMEOUT_SECONDS,
            start_new_session=True,
        )
    except subprocess.TimeoutExpired:
        raise ProcessGroupLookupFailure("timeout") from None
    except (OSError, subprocess.SubprocessError):
        raise ProcessGroupLookupFailure("launch_or_exit") from None
    members = []
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        fields = line.split(None, 2)
        if len(fields) != 3:
            raise ProcessGroupLookupFailure("malformed_output") from None
        try:
            pid, group = int(fields[0]), int(fields[1])
        except ValueError:
            raise ProcessGroupLookupFailure("malformed_output") from None
        if group == process_group_id and not fields[2].startswith("Z"):
            members.append(pid)
    return members


def process_group_active(process: subprocess.Popen) -> bool:
    """Report live group members without reaping the owned group leader."""
    if getattr(process, "_pokedex_group_retired", False):
        return False
    if process.returncode is not None:
        members = active_process_group_members(process.pid)
        if members is None:
            raise RuntimeError("cannot verify process group after its leader was reaped")
        if members:
            raise RuntimeError("process group leader was reaped while descendants remain")
        return False
    leader_status = observed_returncode_without_reaping(process)
    members = active_process_group_members(process.pid)
    if members is None:
        raise RuntimeError("process group membership lookup failed")
    if leader_status is None and process.pid not in members:
        # The leader may exit between WNOWAIT and the membership snapshot.
        # Recheck while retaining the unreaped Popen identity before rejecting
        # the snapshot or allowing later cleanup to classify the group.
        leader_status = observed_returncode_without_reaping(process)
        if leader_status is None:
            raise RuntimeError("live process-group leader was absent from membership lookup")
    # A running or unreaped (zombie) Popen leader pins its PID and process-group
    # identity. The caller may signal that group only while this handle owns it.
    return bool(members)


def observed_returncode_without_reaping(process: subprocess.Popen) -> int | None:
    """Observe child completion while retaining its PID until group cleanup."""
    if process.returncode is not None:
        return process.returncode
    if not hasattr(os, "waitid") or not hasattr(os, "WNOWAIT"):
        raise RuntimeError("platform cannot observe child exit without reaping its identity")
    status = os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    if status is None or status.si_pid == 0:
        return None
    if status.si_code == os.CLD_EXITED:
        return status.si_status
    return -status.si_status


def reap_verified_group_leader(process: subprocess.Popen, exit_status: int) -> int:
    """Reap only after the owned group is verified empty, then retire its PID."""
    if getattr(process, "_pokedex_group_retired", False):
        return process._pokedex_exit_status
    if process.returncode is not None:
        raise RuntimeError("cannot retire an already-reaped process-group identity")
    observed = observed_returncode_without_reaping(process)
    if observed is None or observed != exit_status:
        raise RuntimeError("verifier exit status changed before identity retirement")
    status = process.wait()
    process._pokedex_exit_status = exit_status
    process._pokedex_group_retired = True
    process._pokedex_owned_pgid = None
    process._pokedex_owned_sid = None
    if status != exit_status:
        raise RuntimeError("reaped process status disagrees with observed verifier status")
    return exit_status


def publish_verifier_completion(path: Path, binding: dict, pid: int, status: int) -> None:
    payload = {**binding, "verifier_pid": pid, "verifier_status": status}
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent,
            prefix=".verifier-completion-", delete=False,
        ) as stream:
            temporary = Path(stream.name)
            json.dump(payload, stream, sort_keys=True, separators=(",", ":"))
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass


def signal_group(process_group_id: int, signum: int) -> None:
    try:
        os.killpg(process_group_id, signum)
    except ProcessLookupError:
        pass


def bind_owned_session_leader(process: subprocess.Popen) -> None:
    """Record the kernel-verified session/group identity of a new-session child."""
    if process.returncode is not None:
        raise RuntimeError("cannot bind a reaped process-group leader")
    pgid = os.getpgid(process.pid)
    sid = os.getsid(process.pid)
    if pgid != process.pid or sid != process.pid:
        raise RuntimeError("child is not its owned session and process-group leader")
    process._pokedex_owned_pgid = pgid
    process._pokedex_owned_sid = sid


def signal_owned_group(process: subprocess.Popen, signum: int) -> None:
    """Signal only while the unreaped Popen still pins its verified session."""
    if process.returncode is not None:
        raise RuntimeError("refusing to signal a reaped process-group leader")
    if (getattr(process, "_pokedex_owned_pgid", None) != process.pid or
            getattr(process, "_pokedex_owned_sid", None) != process.pid):
        raise RuntimeError("refusing to signal an unbound process group")
    # WNOWAIT detects exit without releasing the PID. Recheck both kernel
    # identities immediately before every numeric process-group signal.
    observed_returncode_without_reaping(process)
    # Require fresh kernel confirmation even when WNOWAIT reports an exited
    # but unreaped leader. If the OS no longer confirms the IDs, fail closed.
    try:
        group_id = os.getpgid(process.pid)
        session_id = os.getsid(process.pid)
    except OSError as error:
        raise RuntimeError("owned process-group identity is not currently verifiable") from error
    if group_id != process.pid or session_id != process.pid:
        raise RuntimeError("owned process-group identity is not currently verifiable")
    signal_group(process.pid, signum)


def _process_group_wrapper(command: list[str], child_status_fd: int | None = None) -> int:
    def record_signal(_signum, _frame):
        return None

    old_handlers = {}
    for signum in (signal.SIGTERM, signal.SIGINT):
        old_handlers[signum] = signal.getsignal(signum)
        signal.signal(signum, record_signal)
    try:
        child = subprocess.Popen(command)
        child_status = child.wait()
        reported_status = child_status if child_status >= 0 else 128 - child_status
        status_write_failed = False
        if child_status_fd is not None:
            try:
                payload = f"{reported_status}\n".encode("ascii")
                if os.write(child_status_fd, payload) != len(payload):
                    status_write_failed = True
            except OSError:
                status_write_failed = True
            finally:
                os.close(child_status_fd)
        # Keep the process-group leader alive until command descendants exit.
        drain_deadline = time.monotonic() + GROUP_DRAIN_SECONDS
        lookup_failure_deadline = None
        lookup_failure_category = None
        term_sent = False
        while True:
            try:
                members = active_process_group_members(os.getpgrp())
            except ProcessGroupLookupFailure as error:
                members = None
                lookup_failure_category = error.category
            else:
                lookup_failure_category = None
            if members is None:
                if lookup_failure_deadline is None:
                    lookup_failure_deadline = time.monotonic() + GROUP_DRAIN_SECONDS
                elif time.monotonic() >= lookup_failure_deadline:
                    # Do not signal a group whose membership cannot be checked.
                    # Exit nonzero so the parent records cleanup as uncertain.
                    if lookup_failure_category is not None:
                        print(
                            f"process-group lookup {lookup_failure_category}",
                            file=sys.stderr,
                        )
                    return 125
                time.sleep(0.05)
                continue
            lookup_failure_deadline = None
            if set(members).issubset({os.getpid()}):
                break
            if not term_sent and time.monotonic() >= drain_deadline:
                if os.getpgrp() != os.getpid() or os.getsid(0) != os.getpid():
                    return 125
                signal_group(os.getpgrp(), signal.SIGTERM)
                term_sent = True
            # If a descendant ignores TERM, remain the unreaped group leader.
            # The outer supervisor can then verify membership and escalate to
            # KILL without targeting a retired numeric process-group ID.
            time.sleep(0.05)
        if status_write_failed:
            return 125
        return reported_status
    finally:
        for signum, handler in old_handlers.items():
            signal.signal(signum, handler)


def stop_process_groups(
    processes: list[subprocess.Popen],
    grace_seconds: float,
    poll_seconds: float,
) -> bool:
    def membership(process):
        try:
            return process_group_active(process)
        except (OSError, RuntimeError):
            return None

    unresolved = set()
    for process in processes:
        state = membership(process)
        if state is True or state is None:
            try:
                # Membership may be unavailable, but a signal is still safe
                # only while this unreaped child pins the verified session.
                signal_owned_group(process, signal.SIGTERM)
            except (OSError, RuntimeError):
                unresolved.add(process)

    grace_deadline = time.monotonic() + max(0, grace_seconds)
    while time.monotonic() < grace_deadline and any(membership(p) is not False for p in processes):
        time.sleep(poll_seconds)

    forced = False
    for process in processes:
        if membership(process) is not False:
            try:
                signal_owned_group(process, signal.SIGKILL)
                forced = True
            except (OSError, RuntimeError):
                unresolved.add(process)

    kill_deadline = time.monotonic() + GROUP_KILL_WAIT_SECONDS
    while time.monotonic() < kill_deadline and any(membership(p) is not False for p in processes):
        time.sleep(poll_seconds)
    unresolved = {process for process in processes if membership(process) is not False}
    for process in processes:
        if process not in unresolved:
            if process.returncode is None:
                status = observed_returncode_without_reaping(process)
                if status is None:
                    raise RuntimeError("process exited before verified cleanup completed")
                reap_verified_group_leader(process, status)
    if unresolved:
        raise RuntimeError("process-group cleanup could not be verified after SIGKILL")
    return forced


def supervise_processes(
    verifier_command: list[str],
    observer_command_factory,
    deadline_monotonic: float,
    terminate_grace_seconds: float = 5.0,
    poll_seconds: float = 0.05,
    completion_record: Path | None = None,
    completion_binding: dict | None = None,
) -> dict:
    interrupted = False
    old_handlers = {}

    def request_stop(signum, _frame):
        nonlocal interrupted
        interrupted = True

    for signum in (signal.SIGTERM, signal.SIGINT):
        old_handlers[signum] = signal.getsignal(signum)
        signal.signal(signum, request_stop)

    processes = []
    verifier = observer = None
    deadline_reached = False
    verifier_timed_out = False
    forced_shutdown = False
    completion_notification_error = None
    residual_groups = [False, False]
    status_read_fd = status_write_fd = None
    verifier_status_buffer = bytearray()
    verifier_status = None

    def refresh_verifier_status() -> None:
        nonlocal verifier_status
        if status_read_fd is None or verifier_status is not None:
            return
        try:
            data = os.read(status_read_fd, 64)
        except BlockingIOError:
            return
        except OSError:
            verifier_status = 125
            return
        if not data:
            verifier_status = 125
            return
        verifier_status_buffer.extend(data)
        if len(verifier_status_buffer) > 64 or b"\n" not in verifier_status_buffer:
            if len(verifier_status_buffer) > 64:
                verifier_status = 125
            return
        line, separator, remainder = verifier_status_buffer.partition(b"\n")
        if not separator or remainder:
            verifier_status = 125
            return
        try:
            verifier_status = int(line.decode("ascii"))
        except (UnicodeError, ValueError):
            verifier_status = 125

    def close_status_pipe() -> None:
        nonlocal status_read_fd, status_write_fd
        for descriptor_name in ("status_read_fd", "status_write_fd"):
            descriptor = status_read_fd if descriptor_name == "status_read_fd" else status_write_fd
            if descriptor is not None:
                try:
                    os.close(descriptor)
                except OSError:
                    pass
                if descriptor_name == "status_read_fd":
                    status_read_fd = None
                else:
                    status_write_fd = None

    try:
        status_read_fd, status_write_fd = os.pipe()
        os.set_blocking(status_read_fd, False)
        verifier_argv = [
            sys.executable,
            __file__,
            "--process-group-wrapper",
            json.dumps(verifier_command),
            "--child-status-fd",
            str(status_write_fd),
        ]
        if interrupted or time.monotonic() >= deadline_monotonic:
            deadline_reached = not interrupted
            verifier_timed_out = deadline_reached
            return {
                "verifier_status": 125,
                "observer_status": 125,
                "deadline_reached": deadline_reached,
                "verifier_timed_out": verifier_timed_out,
                "interrupted": interrupted,
                "verifier_residual_group": False,
                "observer_residual_group": False,
                "forced_shutdown": False,
            }
        verifier = subprocess.Popen(
            verifier_argv, start_new_session=True, pass_fds=(status_write_fd,)
        )
        os.close(status_write_fd)
        status_write_fd = None
        processes.append(verifier)
        bind_owned_session_leader(verifier)
        if interrupted or time.monotonic() >= deadline_monotonic:
            deadline_reached = not interrupted
            refresh_verifier_status()
            verifier_timed_out = deadline_reached and verifier_status is None
            residual_groups[0] = process_group_active(verifier)
            forced_shutdown = stop_process_groups(
                [verifier], terminate_grace_seconds, poll_seconds
            )
            refresh_verifier_status()
            return {
                "verifier_status": verifier_status if verifier_status is not None else 125,
                "observer_status": 125,
                "deadline_reached": deadline_reached,
                "verifier_timed_out": verifier_timed_out,
                "interrupted": interrupted,
                "verifier_residual_group": residual_groups[0],
                "observer_residual_group": False,
                "forced_shutdown": forced_shutdown,
            }
        observer_command = observer_command_factory(verifier.pid)
        observer_argv = [
            sys.executable,
            __file__,
            "--process-group-wrapper",
            json.dumps(observer_command),
        ]
        # Include factory and serialization time in the admission decision.
        if interrupted or time.monotonic() >= deadline_monotonic:
            deadline_reached = not interrupted
            refresh_verifier_status()
            verifier_timed_out = deadline_reached and verifier_status is None
            residual_groups[0] = process_group_active(verifier)
            forced_shutdown = stop_process_groups(
                [verifier], terminate_grace_seconds, poll_seconds
            )
            refresh_verifier_status()
            return {
                "verifier_status": verifier_status if verifier_status is not None else 125,
                "observer_status": 125,
                "deadline_reached": deadline_reached,
                "verifier_timed_out": verifier_timed_out,
                "interrupted": interrupted,
                "verifier_residual_group": residual_groups[0],
                "observer_residual_group": False,
                "forced_shutdown": forced_shutdown,
            }
        observer = subprocess.Popen(observer_argv, start_new_session=True)
        processes.append(observer)
        bind_owned_session_leader(observer)
        while True:
            refresh_verifier_status()
            if interrupted:
                residual_groups = [process_group_active(process) for process in processes]
                forced_shutdown = stop_process_groups(processes, terminate_grace_seconds, poll_seconds)
                break
            verifier_wrapper_status = observed_returncode_without_reaping(verifier)
            if verifier_wrapper_status is not None and not getattr(verifier, "_pokedex_group_retired", False):
                if not process_group_active(verifier):
                    # The nonblocking status read at the top of this loop can
                    # race the wrapper's final write. Once the wrapper group is
                    # verified empty, read that terminal status before fallback.
                    refresh_verifier_status()
                    reap_verified_group_leader(verifier, verifier_wrapper_status)
                    if verifier_status is None:
                        verifier_status = 125
                    if completion_record is not None and completion_binding is not None:
                        try:
                            publish_verifier_completion(
                                completion_record, completion_binding, verifier.pid, verifier_status
                            )
                        except OSError as error:
                            completion_notification_error = f"{type(error).__name__}: {error}"
                else:
                    forced_shutdown = stop_process_groups(
                        [verifier], terminate_grace_seconds, poll_seconds
                    ) or forced_shutdown
                    refresh_verifier_status()
                    if verifier_status is None:
                        verifier_status = 125
                    if completion_record is not None and completion_binding is not None:
                        try:
                            publish_verifier_completion(
                                completion_record, completion_binding, verifier.pid, verifier_status
                            )
                        except OSError as error:
                            completion_notification_error = f"{type(error).__name__}: {error}"
            observer_status = observed_returncode_without_reaping(observer)
            verifier_group_retired = getattr(verifier, "_pokedex_group_retired", False)
            if verifier_status is not None and verifier_group_retired and observer_status is not None:
                if interrupted:
                    residual_groups = [process_group_active(process) for process in processes]
                    forced_shutdown = stop_process_groups(processes, terminate_grace_seconds, poll_seconds)
                    break
                break
            if interrupted or time.monotonic() >= deadline_monotonic:
                deadline_reached = not interrupted
                verifier_timed_out = verifier_status is None
                residual_groups = [process_group_active(process) for process in processes]
                forced_shutdown = stop_process_groups(
                    processes, terminate_grace_seconds, poll_seconds
                )
                break
            time.sleep(poll_seconds)

        # A completed leader can leave grandchildren in its process group.
        if not deadline_reached and not interrupted:
            residual_groups = [process_group_active(process) for process in processes]
        if any(residual_groups):
            forced_shutdown = stop_process_groups(
                [process for process, remains in zip(processes, residual_groups) if remains],
                terminate_grace_seconds,
                poll_seconds,
            ) or forced_shutdown
        refresh_verifier_status()
        if not getattr(verifier, "_pokedex_group_retired", False):
            verifier_wrapper_status = observed_returncode_without_reaping(verifier)
            if verifier_wrapper_status is None:
                if verifier_status is None:
                    verifier_status = 125
            else:
                reap_verified_group_leader(verifier, verifier_wrapper_status)
        if verifier_status is None:
            verifier_status = 125
        if not getattr(observer, "_pokedex_group_retired", False):
            observer_status = reap_verified_group_leader(observer, observer_status)
        else:
            observer_status = observer._pokedex_exit_status
        return {
            "verifier_status": verifier_status,
            "observer_status": observer_status,
            "deadline_reached": deadline_reached,
            "verifier_timed_out": verifier_timed_out,
            "interrupted": interrupted,
            "verifier_residual_group": residual_groups[0],
            "observer_residual_group": residual_groups[1],
            "forced_shutdown": forced_shutdown,
            "completion_notification_error": completion_notification_error,
        }
    finally:
        lingering = []
        membership_uncertain = []
        for process in processes:
            try:
                if process_group_active(process):
                    lingering.append(process)
            except Exception:
                membership_uncertain.append(process)
        try:
            cleanup_targets = list(dict.fromkeys(lingering + membership_uncertain))
            if cleanup_targets:
                stop_process_groups(cleanup_targets, terminate_grace_seconds, poll_seconds)
        finally:
            close_status_pipe()
            for signum, handler in old_handlers.items():
                signal.signal(signum, handler)
        if membership_uncertain:
            raise RuntimeError(
                "process-group cleanup is uncertain; membership could not be verified"
            )


def run_app_supervisor() -> int:
    identity, job = job_context_from_environment()
    now_wall = datetime.now(timezone.utc)
    deadline = supervisor_workload_deadline(
        job["started_at"],
        now_wall,
        time.monotonic(),
        float(os.environ["PIKADEX_APP_STEP_DEADLINE_MONOTONIC"]),
    )
    build_root = os.environ["PIKADEX_RELEASE_BUILD_ROOT"]
    rendezvous_root = Path(tempfile.mkdtemp(
        prefix="pikadex-verifier-rendezvous-", dir=os.environ["RUNNER_TEMP"]
    ))
    os.chmod(rendezvous_root, 0o700)
    completion_record = rendezvous_root / "completion.json"
    verifier_command = [sys.executable, "Scripts/ci_catalog_verification.py", "app"]

    def observer_command(verifier_pid: int) -> list[str]:
        return [
            sys.executable,
            "Scripts/capture_enumeration_xcresult.py",
            build_root,
            "--watch-verifier-pid",
            str(verifier_pid),
            "--completion-record",
            str(completion_record),
            "--completion-binding-json",
            json.dumps(identity, sort_keys=True, separators=(",", ":")),
            "--wait-timeout-seconds",
            "7200",
            "--max-files",
            "10000",
            "--max-bytes",
            "536870912",
            "--copy-timeout-seconds",
            "45",
        ]

    try:
        result = supervise_processes(
            verifier_command, observer_command, deadline,
            completion_record=completion_record, completion_binding=identity,
        )
    finally:
        try:
            completion_record.unlink()
        except FileNotFoundError:
            pass
        except OSError as error:
            print(f"::warning::Verifier completion rendezvous cleanup failed: {error}", file=sys.stderr)
        try:
            rendezvous_root.rmdir()
        except OSError as error:
            print(f"::warning::Verifier completion rendezvous cleanup failed: {error}", file=sys.stderr)
    print(
        "App process supervision: "
        f"verifier={result['verifier_status']} observer={result['observer_status']} "
        f"deadline={result['deadline_reached']} verifier_timed_out={result['verifier_timed_out']} "
        f"forced_shutdown={result['forced_shutdown']} "
        f"verifier_residual={result['verifier_residual_group']} "
        f"observer_residual={result['observer_residual_group']}",
        flush=True,
    )
    if result.get("completion_notification_error"):
        print(
            f"::warning::Verifier completion notification failed: {result['completion_notification_error']}",
            file=sys.stderr,
        )
    if result["verifier_timed_out"] or result["interrupted"]:
        return 124
    if result["verifier_residual_group"]:
        print("::error::A verifier process group outlived its leader", file=sys.stderr)
        return 125
    if result["observer_residual_group"]:
        print("::error::The optional enumeration observer outlived its leader", file=sys.stderr)
    if result["verifier_status"] != 0:
        return result["verifier_status"] if result["verifier_status"] > 0 else 1
    if result["observer_status"] != 0:
        print(
            "::error::Enumeration result observer failed with status "
            f"{result['observer_status']}; canonical verifier status is 0",
            file=sys.stderr,
        )
    return 0


def fetch_jobs(identity: dict) -> list[dict]:
    url = API.format(run=identity["run_id"], attempt=identity["run_attempt"])
    request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "PikaDex-CI-deadline-guard"})
    with urllib.request.urlopen(request, timeout=5) as response:
        if response.status != 200:
            raise ValueError(f"Jobs API returned HTTP {response.status}")
        payload = json.load(response)
    if payload.get("total_count") != len(payload.get("jobs", [])):
        raise ValueError("incomplete Jobs API response")
    return payload["jobs"]


def main() -> int:
    try:
        parser = argparse.ArgumentParser()
        parser.add_argument("--evidence", action="store_true")
        parser.add_argument("--max-minutes", type=int)
        parser.add_argument("--minimum-minutes", type=int, default=0)
        parser.add_argument("--reserve-minutes", type=int, default=0)
        parser.add_argument("--supervise-app", action="store_true")
        parser.add_argument("--emit-step-deadline", action="store_true")
        parser.add_argument("--process-group-wrapper")
        parser.add_argument("--child-status-fd", type=int)
        mode = parser.parse_args()
        if mode.process_group_wrapper is not None:
            return _process_group_wrapper(
                json.loads(mode.process_group_wrapper), mode.child_status_fd
            )
        if mode.child_status_fd is not None:
            raise ValueError("child-status-fd requires process-group-wrapper")
        if mode.supervise_app:
            if (mode.evidence or mode.max_minutes is not None or mode.reserve_minutes
                    or mode.minimum_minutes or mode.emit_step_deadline):
                raise ValueError("supervise-app cannot be combined with guard options")
            return run_app_supervisor()
        if mode.emit_step_deadline and mode.evidence:
            raise ValueError("step deadline output is only valid for workload guards")
        if mode.max_minutes is not None and mode.max_minutes < 1:
            raise ValueError("max-minutes must be positive")
        if mode.minimum_minutes < 0:
            raise ValueError("minimum-minutes must not be negative")
        if mode.evidence and mode.minimum_minutes:
            raise ValueError("minimum-minutes is only valid for workload guards")
        if mode.reserve_minutes < 0 or (mode.reserve_minutes and not mode.evidence):
            raise ValueError("reserve-minutes is only valid for evidence guards")
        identity, job = job_context_from_environment()
        now = datetime.now(timezone.utc)
        if mode.evidence:
            minutes = remaining_evidence_minutes([job], identity, now, mode.reserve_minutes)
            if mode.max_minutes is not None:
                minutes = min(minutes, mode.max_minutes)
        else:
            minutes = workload_guard_minutes(
                [job], identity, now,
                minimum_minutes=mode.minimum_minutes,
                maximum_minutes=mode.max_minutes,
            )
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            output.write(f"minutes={minutes}\n")
            if mode.emit_step_deadline:
                scheduled_deadline = time.monotonic() + minutes * 60
                output.write(f"step_deadline_monotonic={scheduled_deadline:.9f}\n")
        return 0
    except Exception as error:
        print(f"workload deadline guard failed: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
