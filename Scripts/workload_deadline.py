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
GROUP_DRAIN_SECONDS = 1.0
GROUP_KILL_WAIT_SECONDS = 2.0


def remaining_minutes(jobs: list[dict], identity: dict, now: datetime) -> int:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("runner timestamp must include timezone")
    job = bound_job(jobs, identity)
    started = parse_start(job, identity)
    elapsed = (now.astimezone(timezone.utc) - started).total_seconds()
    if elapsed < -CLOCK_SKEW_SECONDS:
        raise ValueError("runner clock precedes GitHub job start")
    remaining = WORKLOAD_SECONDS - max(0, elapsed) - GUARD_SECONDS
    return positive_minutes(remaining, "workload deadline reached")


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


def positive_minutes(remaining: float, error: str) -> int:
    minutes = math.floor(remaining / 60)
    if minutes < 1:
        raise TimeoutError(error)
    return minutes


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


def active_process_group_members(process_group_id: int) -> list[int] | None:
    try:
        result = subprocess.run(
            ["ps", "-Ao", "pid=,pgid=,stat="],
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
            start_new_session=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    members = []
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        fields = line.split(None, 2)
        if len(fields) != 3:
            return None
        try:
            pid, group = int(fields[0]), int(fields[1])
        except ValueError:
            return None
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


def _process_group_wrapper(command: list[str]) -> int:
    def record_signal(_signum, _frame):
        return None

    old_handlers = {}
    for signum in (signal.SIGTERM, signal.SIGINT):
        old_handlers[signum] = signal.getsignal(signum)
        signal.signal(signum, record_signal)
    try:
        child = subprocess.Popen(command)
        child_status = child.wait()
        # Keep the process-group leader alive until command descendants exit.
        drain_deadline = time.monotonic() + GROUP_DRAIN_SECONDS
        lookup_failure_deadline = None
        term_sent = False
        while True:
            members = active_process_group_members(os.getpgrp())
            if members is None:
                if lookup_failure_deadline is None:
                    lookup_failure_deadline = time.monotonic() + GROUP_DRAIN_SECONDS
                elif time.monotonic() >= lookup_failure_deadline:
                    # Do not signal a group whose membership cannot be checked.
                    # Exit nonzero so the parent records cleanup as uncertain.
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
        return child_status if child_status >= 0 else 128 - child_status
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
    try:
        verifier_argv = [
            sys.executable,
            __file__,
            "--process-group-wrapper",
            json.dumps(verifier_command),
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
        verifier = subprocess.Popen(verifier_argv, start_new_session=True)
        processes.append(verifier)
        bind_owned_session_leader(verifier)
        if interrupted or time.monotonic() >= deadline_monotonic:
            deadline_reached = not interrupted
            observed_status = observed_returncode_without_reaping(verifier)
            verifier_timed_out = deadline_reached and observed_status is None
            residual_groups[0] = process_group_active(verifier)
            forced_shutdown = stop_process_groups(
                [verifier], terminate_grace_seconds, poll_seconds
            )
            verifier_status = verifier._pokedex_exit_status
            return {
                "verifier_status": verifier_status,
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
            observed_status = observed_returncode_without_reaping(verifier)
            verifier_timed_out = deadline_reached and observed_status is None
            residual_groups[0] = process_group_active(verifier)
            forced_shutdown = stop_process_groups(
                [verifier], terminate_grace_seconds, poll_seconds
            )
            verifier_status = verifier._pokedex_exit_status
            return {
                "verifier_status": verifier_status,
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
            if interrupted:
                residual_groups = [process_group_active(process) for process in processes]
                forced_shutdown = stop_process_groups(processes, terminate_grace_seconds, poll_seconds)
                break
            verifier_status = observed_returncode_without_reaping(verifier)
            if verifier_status is not None and not getattr(verifier, "_pokedex_group_retired", False):
                if not process_group_active(verifier):
                    verifier_status = reap_verified_group_leader(verifier, verifier_status)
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
                    verifier_status = verifier._pokedex_exit_status
                    if completion_record is not None and completion_binding is not None:
                        try:
                            publish_verifier_completion(
                                completion_record, completion_binding, verifier.pid, verifier_status
                            )
                        except OSError as error:
                            completion_notification_error = f"{type(error).__name__}: {error}"
            observer_status = observed_returncode_without_reaping(observer)
            if verifier_status is not None and observer_status is not None:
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
        if not getattr(verifier, "_pokedex_group_retired", False):
            verifier_status = reap_verified_group_leader(verifier, verifier_status)
        else:
            verifier_status = verifier._pokedex_exit_status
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
            for signum, handler in old_handlers.items():
                signal.signal(signum, handler)
        if membership_uncertain:
            raise RuntimeError(
                "process-group cleanup is uncertain; membership could not be verified"
            )


def run_app_supervisor() -> int:
    identity = {
        "run_id": os.environ["GITHUB_RUN_ID"],
        "run_attempt": os.environ["GITHUB_RUN_ATTEMPT"],
        "head_sha": os.environ["GITHUB_SHA"],
        "job_id": os.environ["PIKADEX_JOB_ID"],
        "started_at": os.environ["PIKADEX_JOB_STARTED_AT"],
    }
    job = bound_job(fetch_jobs(identity), identity)
    now_wall = datetime.now(timezone.utc)
    deadline = monotonic_workload_deadline(
        job["started_at"], now_wall, time.monotonic()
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
        parser.add_argument("--reserve-minutes", type=int, default=0)
        parser.add_argument("--supervise-app", action="store_true")
        parser.add_argument("--process-group-wrapper")
        mode = parser.parse_args()
        if mode.process_group_wrapper is not None:
            return _process_group_wrapper(json.loads(mode.process_group_wrapper))
        if mode.supervise_app:
            if mode.evidence or mode.max_minutes is not None or mode.reserve_minutes:
                raise ValueError("supervise-app cannot be combined with guard options")
            return run_app_supervisor()
        if mode.max_minutes is not None and mode.max_minutes < 1:
            raise ValueError("max-minutes must be positive")
        if mode.reserve_minutes < 0 or (mode.reserve_minutes and not mode.evidence):
            raise ValueError("reserve-minutes is only valid for evidence guards")
        identity = {"run_id": os.environ["GITHUB_RUN_ID"], "run_attempt": os.environ["GITHUB_RUN_ATTEMPT"], "head_sha": os.environ["GITHUB_SHA"]}
        identity["job_id"] = os.environ["PIKADEX_JOB_ID"]
        identity["started_at"] = os.environ["PIKADEX_JOB_STARTED_AT"]
        jobs = fetch_jobs(identity)
        now = datetime.now(timezone.utc)
        minutes = (remaining_evidence_minutes(jobs, identity, now, mode.reserve_minutes) if mode.evidence
                   else remaining_minutes(jobs, identity, now))
        if mode.max_minutes is not None:
            minutes = min(minutes, mode.max_minutes)
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            output.write(f"minutes={minutes}\n")
        return 0
    except Exception as error:
        print(f"workload deadline guard failed: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
