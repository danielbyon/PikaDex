#!/usr/bin/env python3
"""Collect bounded process, simulator, and unified-log lifecycle evidence.

The sampler writes into private run staging while verification is active. A
separate bounded finalization step publishes the finished files after the
canonical verifier exits.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import select
import signal
import stat
import subprocess
import sys
import threading
import time
from typing import BinaryIO, Sequence


MAX_PROCESS_COUNT = 128
MAX_LIVE_LOG_BYTES = 8 * 1024 * 1024
MAX_PROCESS_OUTPUT_BYTES = 2 * 1024 * 1024
MAX_DEVICE_OUTPUT_BYTES = 1024 * 1024
MAX_PROCESS_LIFECYCLE_BYTES = 16 * 1024 * 1024
MAX_SIMULATOR_LIFECYCLE_BYTES = 1024 * 1024
MAX_STATUS_BYTES = 64 * 1024
MAX_PUBLISHED_FILES = 4
MAX_PUBLISHED_BYTES = 26 * 1024 * 1024
MAX_FINALIZATION_SECONDS = 30
MAX_COMMAND_SECONDS = 3
COMMAND_OUTPUT_CHUNK_BYTES = 64 * 1024
COMMAND_TERMINATE_GRACE_SECONDS = 0.25
COMMAND_KILL_WAIT_SECONDS = 1
COMMAND_STARTUP_MARGIN_SECONDS = 0.5
COMMAND_TERMINATION_BUDGET_SECONDS = (
    COMMAND_TERMINATE_GRACE_SECONDS
    + COMMAND_KILL_WAIT_SECONDS
    + COMMAND_STARTUP_MARGIN_SECONDS
)
LOG_PROCESS_TERMINATE_GRACE_SECONDS = 0.5
LOG_PROCESS_KILL_WAIT_SECONDS = 1
LOG_PROCESS_SHUTDOWN_MARGIN_SECONDS = 0.25
PROCESS_GROUP_POLL_INTERVAL_SECONDS = 0.05
LOG_PROCESS_TERMINATION_BUDGET_SECONDS = (
    LOG_PROCESS_TERMINATE_GRACE_SECONDS
    + LOG_PROCESS_KILL_WAIT_SECONDS
    + LOG_PROCESS_SHUTDOWN_MARGIN_SECONDS
)
DEFAULT_SAMPLE_INTERVAL_SECONDS = 5
DEFAULT_SIMULATOR_INTERVAL_SECONDS = 15
PROCESS_HEARTBEAT_SECONDS = 60

STAGING_DIRECTORY = "diagnostic-staging"
LIFECYCLE_DIRECTORY = "simulator-lifecycle"
EVIDENCE_DIRECTORY = "evidence"
DIAGNOSTIC_DIRECTORY = "hosted-simulator-diagnostics"
PUBLISHED_DIRECTORY = "simulator-lifecycle"
PROCESS_LOG_NAME = "process-lifecycle.jsonl"
SIMULATOR_LOG_NAME = "simulator-lifecycle.jsonl"
LIVE_LOG_NAME = "live-unified-log.log"
STATUS_NAME = "sampler-status.json"
COLLECTION_STATUS_NAME = "collection-status.txt"

PROCESS_COMMAND = (
    "/bin/ps",
    "-A",
    "-o",
    "pid=,ppid=,state=,etime=,%cpu=,%mem=,lstart=,comm=,args=",
)
SIMULATOR_COMMAND = ("xcrun", "simctl", "list", "devices", "--json")
UNIFIED_LOG_PREDICATE = (
    'process == "xctest" OR process == "testmanagerd" OR '
    'process == "xcodebuild" OR process == "launchd_sim" OR '
    'process CONTAINS[c] "Simulator" OR process CONTAINS[c] "CoreSimulator" OR '
    'process CONTAINS[c] "Pokedex" OR process == "Modules" OR '
    'process == "PokedexTests" OR process == "PokedexConcurrencyTests"'
)
LOG_COMMAND = (
    "/usr/bin/log",
    "stream",
    "--style",
    "compact",
    "--level",
    "info",
    "--predicate",
    UNIFIED_LOG_PREDICATE,
)

PROCESS_PRIORITY = (
    ("xcodebuild", "xctest", "testmanagerd"),
    ("coresimulator", "simulator", "launchd_sim"),
    ("simctl",),
    ("pokedex", "modules", "databasepipelinetests", "pokedexconcurrencytests"),
)


class SamplerProblem(Exception):
    """The sampler cannot safely create, inspect, or publish its evidence."""


class BoundedWriter:
    def __init__(self, stream: BinaryIO, maximum_bytes: int) -> None:
        self.stream = stream
        self.maximum_bytes = maximum_bytes
        self.bytes_written = 0
        self.truncated = False

    def write(self, value: bytes) -> int:
        remaining = self.maximum_bytes - self.bytes_written
        if remaining <= 0:
            self.truncated = True
            return 0
        selected = value[:remaining]
        self.stream.write(selected)
        self.bytes_written += len(selected)
        if len(selected) != len(value):
            self.truncated = True
        return len(selected)

    def flush(self) -> None:
        self.stream.flush()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def finalization_budget_seconds(
    job_deadline_epoch: float,
    *,
    now_epoch: float | None = None,
    maximum_seconds: int = MAX_FINALIZATION_SECONDS,
) -> int:
    now = time.time() if now_epoch is None else now_epoch
    return max(0, min(maximum_seconds, int(job_deadline_epoch - now)))


def _directory_flags() -> int:
    directory_flag = getattr(os, "O_DIRECTORY", 0)
    nofollow_flag = getattr(os, "O_NOFOLLOW", 0)
    if not directory_flag or not nofollow_flag:
        raise SamplerProblem("reason=no_follow_directory_support")
    return os.O_RDONLY | directory_flag | nofollow_flag


def _verify_private_directory(
    info: os.stat_result, label: str, *, allow_readable: bool = False
) -> None:
    forbidden_mode = 0o022 if allow_readable else 0o077
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_mode & forbidden_mode
    ):
        raise SamplerProblem(f"reason={label}_ownership")


def _open_root(build_root: Path) -> tuple[Path, int]:
    root = Path(os.path.abspath(build_root))
    try:
        before = os.lstat(root)
        _verify_private_directory(before, "build_root", allow_readable=True)
        descriptor = os.open(root, _directory_flags())
        after = os.fstat(descriptor)
        _verify_private_directory(after, "build_root", allow_readable=True)
        if (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino):
            os.close(descriptor)
            raise SamplerProblem("reason=build_root_replaced")
        return root, descriptor
    except SamplerProblem:
        raise
    except OSError as error:
        raise SamplerProblem("reason=build_root_open") from error


def _open_child_directory(
    parent_fd: int,
    name: str,
    *,
    create: bool = False,
    allow_existing: bool = True,
) -> int:
    if create:
        try:
            os.mkdir(name, 0o700, dir_fd=parent_fd)
        except FileExistsError:
            if not allow_existing:
                raise SamplerProblem(f"reason={name.replace('-', '_')}_already_exists")
        except OSError as error:
            raise SamplerProblem(f"reason={name.replace('-', '_')}_create") from error
    try:
        descriptor = os.open(name, _directory_flags(), dir_fd=parent_fd)
        _verify_private_directory(os.fstat(descriptor), name.replace("-", "_"))
        return descriptor
    except SamplerProblem:
        raise
    except OSError as error:
        raise SamplerProblem(f"reason={name.replace('-', '_')}_open") from error


def _open_new_file(parent_fd: int, name: str) -> BinaryIO:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(name, flags, 0o600, dir_fd=parent_fd)
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
            os.close(descriptor)
            raise SamplerProblem("reason=output_file_ownership")
        return os.fdopen(descriptor, "wb")
    except SamplerProblem:
        raise
    except OSError as error:
        raise SamplerProblem(f"reason={name.replace('-', '_')}_create") from error


def _open_staging_directory(build_root: Path) -> tuple[Path, int, int]:
    root, root_fd = _open_root(build_root)
    try:
        staging_fd = _open_child_directory(
            root_fd, STAGING_DIRECTORY, create=True, allow_existing=True
        )
    finally:
        os.close(root_fd)
    try:
        lifecycle_fd = _open_child_directory(
            staging_fd, LIFECYCLE_DIRECTORY, create=True, allow_existing=False
        )
    except BaseException:
        os.close(staging_fd)
        raise
    return root, staging_fd, lifecycle_fd


def _priority(command: str) -> int | None:
    folded = command.casefold()
    for priority, markers in enumerate(PROCESS_PRIORITY):
        if any(marker in folded for marker in markers):
            return priority
    return None


def prioritize_processes(
    process_output: str,
    *,
    maximum: int = MAX_PROCESS_COUNT,
) -> dict[str, object]:
    """Keep the most relevant test and simulator processes within a fixed limit."""
    if maximum <= 0:
        raise ValueError("maximum must be positive")
    matches: list[tuple[int, dict[str, object]]] = []
    matched_ids: set[int] = set()
    for line in process_output.splitlines():
        parts = line.split(None, 11)
        if len(parts) < 12 or not parts[0].isdigit():
            continue
        command = parts[11]
        priority = _priority(command)
        if priority is None:
            continue
        process_id = int(parts[0])
        parent_id = int(parts[1]) if parts[1].isdigit() else 0
        matched_ids.add(process_id)
        matches.append(
            (
                priority,
                {
                    "processID": process_id,
                    "parentProcessID": parent_id,
                    "state": parts[2],
                    "elapsed": parts[3],
                    "processStartTime": " ".join(parts[6:11]),
                    "cpuPercent": parts[4],
                    "memoryPercent": parts[5],
                    "category": PROCESS_PRIORITY[priority][0],
                    "command": command[:256],
                },
            )
        )
    matches.sort(key=lambda item: (item[0], item[1]["processID"]))
    selected = [item[1] for item in matches[:maximum]]
    return {
        "processes": selected,
        "matchedCount": len(matches),
        "matchedProcessIDs": matched_ids,
        "truncated": len(matches) > maximum,
    }


def parse_simulator_devices(output: str) -> list[dict[str, str]]:
    """Extract simulator identifiers and states from simctl JSON output."""
    document = json.loads(output)
    groups = document.get("devices") if isinstance(document, dict) else None
    if not isinstance(groups, dict):
        raise ValueError("simctl output has no device groups")
    devices: list[dict[str, str]] = []
    for runtime, entries in groups.items():
        if not isinstance(runtime, str) or not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            device_id = entry.get("udid")
            name = entry.get("name")
            state = entry.get("state")
            if not all(isinstance(value, str) for value in (device_id, name, state)):
                continue
            record = {
                "deviceID": device_id,
                "name": name,
                "state": state,
                "runtime": runtime,
            }
            device_type = entry.get("deviceTypeIdentifier")
            if isinstance(device_type, str):
                record["deviceTypeIdentifier"] = device_type
            devices.append(record)
    return sorted(devices, key=lambda item: (item["runtime"], item["deviceID"]))


def _stop_command_process(process: subprocess.Popen[bytes]) -> bool:
    try:
        return _stop_owned_process(
            process,
            terminate_grace_seconds=COMMAND_TERMINATE_GRACE_SECONDS,
            kill_wait_seconds=COMMAND_KILL_WAIT_SECONDS,
        )
    finally:
        if process.stderr is not None:
            process.stderr.close()


def _remaining_command_timeout(deadline_epoch: float) -> float:
    remaining = deadline_epoch - time.time() - COMMAND_TERMINATION_BUDGET_SECONDS
    return min(MAX_COMMAND_SECONDS, max(0.0, remaining))


def _run_bounded_command(
    command: Sequence[str],
    *,
    timeout_seconds: float,
    maximum_bytes: int,
) -> tuple[bytes | None, str]:
    if timeout_seconds <= 0:
        return None, "timed_out"
    if maximum_bytes < 0:
        return None, "output_limit"

    process: subprocess.Popen[bytes] | None = None
    stop_attempted = False
    output = bytearray()
    output_bytes = 0
    deadline = time.monotonic() + timeout_seconds
    try:
        process = subprocess.Popen(
            list(command),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
            start_new_session=True,
        )
        assert process.stdout is not None
        assert process.stderr is not None
        streams = (process.stdout, process.stderr)
        for stream in streams:
            os.set_blocking(stream.fileno(), False)

        while streams:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                stopped = _stop_command_process(process)
                stop_attempted = True
                return None, "timed_out" if stopped else "termination_unconfirmed"
            ready, _, _ = select.select(streams, (), (), remaining)
            if not ready:
                stopped = _stop_command_process(process)
                stop_attempted = True
                return None, "timed_out" if stopped else "termination_unconfirmed"

            for stream in ready:
                remaining_bytes = maximum_bytes + 1 - output_bytes
                chunk = os.read(
                    stream.fileno(),
                    min(COMMAND_OUTPUT_CHUNK_BYTES, remaining_bytes),
                )
                if not chunk:
                    streams = tuple(open_stream for open_stream in streams if open_stream != stream)
                    continue
                output_bytes += len(chunk)
                if stream is process.stdout:
                    output.extend(chunk)
                if output_bytes > maximum_bytes:
                    stopped = _stop_command_process(process)
                    stop_attempted = True
                    return None, "output_limit" if stopped else "termination_unconfirmed"

        try:
            return_code = process.wait(timeout=max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            stopped = _stop_command_process(process)
            stop_attempted = True
            return None, "timed_out" if stopped else "termination_unconfirmed"
        if return_code != 0:
            return None, f"exit_{return_code}"
        return bytes(output), "complete"
    except OSError as error:
        if process is not None:
            _stop_command_process(process)
            stop_attempted = True
        return None, f"unavailable_{type(error).__name__}"
    finally:
        if process is not None:
            if process.poll() is None and not stop_attempted:
                _stop_command_process(process)
            for stream in (process.stdout, process.stderr):
                if stream is not None:
                    stream.close()


def _process_is_running(process_id: int | None) -> bool:
    if process_id is None or process_id <= 1:
        return False
    try:
        os.kill(process_id, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _append_json_event(writer: BoundedWriter, event: dict[str, object]) -> bool:
    line = (json.dumps(event, sort_keys=True, separators=(",", ":")) + "\n").encode(
        "utf-8"
    )
    writer.write(line)
    return writer.truncated


def _sample_processes(
    process_command: Sequence[str],
    writer: BoundedWriter,
    active_processes: dict[int, dict[str, object]],
    *,
    maximum_processes: int,
    process_sample_count: int,
    last_heartbeat: float,
    deadline_epoch: float,
) -> tuple[int, float, int, bool, str]:
    timeout_seconds = _remaining_command_timeout(deadline_epoch)
    if timeout_seconds <= 0:
        return (
            process_sample_count,
            last_heartbeat,
            0,
            False,
            "diagnostic_deadline_reached",
        )
    raw, command_state = _run_bounded_command(
        process_command,
        timeout_seconds=timeout_seconds,
        maximum_bytes=MAX_PROCESS_OUTPUT_BYTES,
    )
    if raw is None:
        return process_sample_count, last_heartbeat, 0, False, command_state
    try:
        result = prioritize_processes(
            raw.decode("utf-8", errors="replace"), maximum=maximum_processes
        )
    except (UnicodeError, ValueError):
        return process_sample_count, last_heartbeat, 0, False, "parse_failed"

    observed_at = _utc_now()
    selected = {
        item["processID"]: item for item in result["processes"] if isinstance(item, dict)
    }
    matched_ids = result["matchedProcessIDs"]
    for process_id, item in selected.items():
        previous = active_processes.get(process_id)
        if previous is None:
            active_processes[process_id] = item
            _append_json_event(
                writer,
                {"event": "process_seen", "observedAt": observed_at, **item},
            )
        elif any(
            previous.get(field) != item.get(field)
            for field in (
                "parentProcessID",
                "state",
                "category",
                "command",
                "processStartTime",
            )
        ):
            active_processes[process_id] = item
            _append_json_event(
                writer,
                {"event": "process_changed", "observedAt": observed_at, **item},
            )
    for process_id in list(active_processes):
        if process_id not in matched_ids:
            item = active_processes.pop(process_id)
            _append_json_event(
                writer,
                {
                    "event": "process_exit_observed",
                    "observedAt": observed_at,
                    "processID": process_id,
                    "parentProcessID": item.get("parentProcessID"),
                    "category": item.get("category"),
                    "command": item.get("command"),
                    "lastState": item.get("state"),
                },
            )

    process_sample_count += 1
    now = time.monotonic()
    if now - last_heartbeat >= PROCESS_HEARTBEAT_SECONDS or process_sample_count == 1:
        _append_json_event(
            writer,
            {
                "event": "process_sample",
                "observedAt": observed_at,
                "matchedCount": result["matchedCount"],
                "selectedCount": len(selected),
                "truncated": result["truncated"],
                "processes": [
                    {
                        key: item[key]
                        for key in (
                            "processID",
                            "parentProcessID",
                            "state",
                            "elapsed",
                            "processStartTime",
                            "cpuPercent",
                            "memoryPercent",
                            "category",
                        )
                    }
                    for item in selected.values()
                ],
            },
        )
        last_heartbeat = now
    writer.flush()
    return (
        process_sample_count,
        last_heartbeat,
        int(result["matchedCount"]),
        bool(result["truncated"]),
        "complete",
    )


def _sample_simulators(
    simulator_command: Sequence[str],
    writer: BoundedWriter,
    previous_signature: str | None,
    deadline_epoch: float,
) -> tuple[str | None, int, str]:
    timeout_seconds = _remaining_command_timeout(deadline_epoch)
    if timeout_seconds <= 0:
        return previous_signature, 0, "diagnostic_deadline_reached"
    raw, command_state = _run_bounded_command(
        simulator_command,
        timeout_seconds=timeout_seconds,
        maximum_bytes=MAX_DEVICE_OUTPUT_BYTES,
    )
    if raw is None:
        return previous_signature, 0, command_state
    try:
        devices = parse_simulator_devices(raw.decode("utf-8", errors="strict"))
    except (UnicodeError, json.JSONDecodeError, ValueError):
        return previous_signature, 0, "parse_failed"
    signature = json.dumps(devices, sort_keys=True, separators=(",", ":"))
    if signature != previous_signature:
        _append_json_event(
            writer,
            {"event": "simulator_state_snapshot", "observedAt": _utc_now(), "devices": devices},
        )
        writer.flush()
    return signature, len(devices), "complete"


def _start_log_stream(command: Sequence[str] | None) -> subprocess.Popen[bytes] | None:
    if command is None:
        return None
    return subprocess.Popen(
        list(command),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        bufsize=0,
    )


def _process_group_exists(process_group_id: int) -> bool:
    try:
        os.killpg(process_group_id, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return True


def _wait_for_process_group_exit(
    process: subprocess.Popen[bytes],
    process_group_id: int,
    timeout_seconds: float,
) -> bool:
    """Wait for the owned process group to exit within the time limit."""
    group_deadline = time.monotonic() + max(0.0, timeout_seconds)
    while _process_group_exists(process_group_id):
        remaining = group_deadline - time.monotonic()
        if remaining <= 0:
            return False
        interval = min(PROCESS_GROUP_POLL_INTERVAL_SECONDS, remaining)
        if process.poll() is None:
            try:
                process.wait(timeout=interval)
            except subprocess.TimeoutExpired:
                pass
        remaining = group_deadline - time.monotonic()
        if remaining > 0:
            select.select([], [], [], min(interval, remaining))
    return True


def _stop_owned_process(
    process: subprocess.Popen[bytes],
    *,
    deadline_epoch: float | None = None,
    terminate_grace_seconds: float = LOG_PROCESS_TERMINATE_GRACE_SECONDS,
    kill_wait_seconds: float = LOG_PROCESS_KILL_WAIT_SECONDS,
) -> bool:
    """Stop the owned log group and report whether all of its processes exited."""
    def wait_budget(requested_seconds: float) -> float:
        if deadline_epoch is None:
            return requested_seconds
        return min(requested_seconds, max(0.0, deadline_epoch - time.time()))

    try:
        process_group_id = process.pid
        leader_running = process.poll() is None
        group_running = _process_group_exists(process_group_id)
        if leader_running or group_running:
            try:
                os.killpg(process_group_id, signal.SIGTERM)
            except ProcessLookupError:
                pass
            except OSError:
                if leader_running:
                    process.terminate()
            terminate_wait = wait_budget(terminate_grace_seconds)
            if terminate_wait > 0:
                _wait_for_process_group_exit(
                    process, process_group_id, terminate_wait
                )
            group_running = _process_group_exists(process_group_id)
            if group_running:
                try:
                    os.killpg(process_group_id, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                except OSError:
                    if leader_running and process.poll() is None:
                        process.kill()
                kill_wait = wait_budget(kill_wait_seconds)
                if kill_wait > 0:
                    _wait_for_process_group_exit(
                        process, process_group_id, kill_wait
                    )
    finally:
        if process.stdout is not None:
            process.stdout.close()
    return process.poll() is not None and not _process_group_exists(process_group_id)


def _drain_log_stream(
    process: subprocess.Popen[bytes], writer: BoundedWriter, *, timeout_seconds: float = 0
) -> tuple[str, bool]:
    if process.stdout is None:
        return "unavailable", False
    try:
        ready, _, _ = select.select([process.stdout], [], [], timeout_seconds)
    except (OSError, ValueError):
        return "read_failed", False
    if not ready:
        return "running", False
    remaining = writer.maximum_bytes - writer.bytes_written
    if remaining <= 0:
        return "byte_limit", True
    try:
        chunk = os.read(process.stdout.fileno(), min(65_536, remaining))
    except OSError:
        return "read_failed", False
    if not chunk:
        return ("ended" if process.poll() == 0 else "failed"), False
    writer.write(chunk)
    writer.flush()
    if writer.truncated or writer.bytes_written >= writer.maximum_bytes:
        return "byte_limit", True
    return "running", False


def _write_status_file(stage_fd: int, status: dict[str, object]) -> None:
    data = (json.dumps(status, indent=2, sort_keys=True) + "\n").encode("utf-8")
    if len(data) > MAX_STATUS_BYTES:
        raise SamplerProblem("reason=status_file_limit")
    temporary = f".{STATUS_NAME}.{os.getpid()}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(temporary, flags, 0o600, dir_fd=stage_fd)
        with os.fdopen(descriptor, "wb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.rename(temporary, STATUS_NAME, src_dir_fd=stage_fd, dst_dir_fd=stage_fd)
    except OSError as error:
        try:
            os.unlink(temporary, dir_fd=stage_fd)
        except OSError:
            pass
        raise SamplerProblem("reason=status_file_write") from error


def collect_lifecycle(
    build_root: Path,
    *,
    deadline_epoch: float,
    verifier_pid: int | None,
    requested_destination: str,
    run_id: str,
    attempt: str,
    process_command: Sequence[str] | None = PROCESS_COMMAND,
    devices_command: Sequence[str] | None = SIMULATOR_COMMAND,
    log_command: Sequence[str] | None = LOG_COMMAND,
    sample_interval_seconds: float = DEFAULT_SAMPLE_INTERVAL_SECONDS,
    simulator_interval_seconds: float = DEFAULT_SIMULATOR_INTERVAL_SECONDS,
    max_log_bytes: int = MAX_LIVE_LOG_BYTES,
    stop_event: threading.Event | None = None,
) -> dict[str, object]:
    """Record relevant process and simulator changes until a fixed deadline."""
    if deadline_epoch <= 0 or sample_interval_seconds <= 0 or simulator_interval_seconds <= 0:
        raise SamplerProblem("reason=invalid_sampler_arguments")
    if verifier_pid is None or verifier_pid <= 0:
        raise SamplerProblem("reason=missing_verifier_pid")
    if max_log_bytes <= 0 or max_log_bytes > MAX_LIVE_LOG_BYTES:
        raise SamplerProblem("reason=invalid_log_limit")
    started_at = _utc_now()
    root, staging_fd, stage_fd = _open_staging_directory(build_root)
    del root
    process_file: BinaryIO | None = None
    simulator_file: BinaryIO | None = None
    live_log_file: BinaryIO | None = None
    log_process: subprocess.Popen[bytes] | None = None
    process_writer: BoundedWriter | None = None
    simulator_writer: BoundedWriter | None = None
    live_log_writer: BoundedWriter | None = None
    active_processes: dict[int, dict[str, object]] = {}
    process_samples = 0
    simulator_samples = 0
    simulator_device_count = 0
    matched_count = 0
    processes_truncated = False
    simulator_signature: str | None = None
    process_command_state = "not_started"
    simulator_command_state = "not_started"
    live_log_state = "unavailable"
    stop_reason = "deadline"
    last_heartbeat = 0.0
    now = time.time()
    next_process_sample = time.monotonic()
    next_simulator_sample = next_process_sample
    next_simulator_at = now

    try:
        process_file = _open_new_file(stage_fd, PROCESS_LOG_NAME)
        simulator_file = _open_new_file(stage_fd, SIMULATOR_LOG_NAME)
        live_log_file = _open_new_file(stage_fd, LIVE_LOG_NAME)
        process_writer = BoundedWriter(process_file, MAX_PROCESS_LIFECYCLE_BYTES)
        simulator_writer = BoundedWriter(simulator_file, MAX_SIMULATOR_LIFECYCLE_BYTES)
        live_log_writer = BoundedWriter(live_log_file, max_log_bytes)
        if log_command is not None:
            minimum_startup_time = (
                LOG_PROCESS_TERMINATION_BUDGET_SECONDS
                + COMMAND_STARTUP_MARGIN_SECONDS
            )
            if deadline_epoch - time.time() <= minimum_startup_time:
                live_log_state = "skipped_deadline"
            else:
                try:
                    log_process = _start_log_stream(log_command)
                    live_log_state = "running" if log_process is not None else "unavailable"
                except OSError as error:
                    live_log_state = f"unavailable_{type(error).__name__}"

        while True:
            wall_now = time.time()
            monotonic_now = time.monotonic()
            if stop_event is not None and stop_event.is_set():
                stop_reason = "canceled"
                break
            collection_deadline_epoch = deadline_epoch
            if log_process is not None:
                collection_deadline_epoch -= LOG_PROCESS_TERMINATION_BUDGET_SECONDS
            if wall_now >= collection_deadline_epoch:
                stop_reason = "deadline"
                break
            if verifier_pid is not None and not _process_is_running(verifier_pid):
                stop_reason = "verifier_exited"
                break

            if process_command is not None and monotonic_now >= next_process_sample:
                (
                    process_samples,
                    last_heartbeat,
                    matched_count,
                    processes_truncated,
                    process_command_state,
                ) = _sample_processes(
                    process_command,
                    process_writer,
                    active_processes,
                    maximum_processes=MAX_PROCESS_COUNT,
                    process_sample_count=process_samples,
                last_heartbeat=last_heartbeat,
                deadline_epoch=deadline_epoch,
            )
            next_process_sample = time.monotonic() + sample_interval_seconds
            if devices_command is not None and wall_now >= next_simulator_at:
                simulator_signature, simulator_device_count, simulator_command_state = (
                    _sample_simulators(
                        devices_command,
                        simulator_writer,
                        simulator_signature,
                        deadline_epoch,
                    )
                )
                simulator_samples += 1
                next_simulator_at = time.time() + simulator_interval_seconds

            if log_process is not None and log_process.poll() is not None:
                if live_log_state == "running":
                    live_log_state = "ended" if log_process.returncode == 0 else "failed"
                stopped = _stop_owned_process(
                    log_process, deadline_epoch=deadline_epoch
                )
                if not stopped:
                    live_log_state = "termination_unconfirmed"
                log_process = None

            deadline_remaining = max(
                0.0, collection_deadline_epoch - time.time()
            )
            if deadline_remaining <= 0:
                stop_reason = "deadline"
                break
            wait_seconds = min(
                deadline_remaining,
                max(0.01, next_process_sample - time.monotonic()),
                max(0.01, next_simulator_at - time.time()),
            )
            if log_process is not None and log_process.stdout is not None:
                live_log_state, hit_limit = _drain_log_stream(
                    log_process, live_log_writer, timeout_seconds=wait_seconds
                )
                if hit_limit:
                    stopped = _stop_owned_process(
                        log_process, deadline_epoch=deadline_epoch
                    )
                    if not stopped:
                        live_log_state = "termination_unconfirmed"
                    log_process = None
            elif stop_event is not None:
                stop_event.wait(wait_seconds)
            else:
                select.select([], [], [], wait_seconds)

        if stop_reason == "verifier_exited" and log_process is not None:
            stopped = _stop_owned_process(
                log_process, deadline_epoch=deadline_epoch
            )
            log_process = None
            if live_log_state == "running":
                live_log_state = "stopped" if stopped else "termination_unconfirmed"
        if stop_reason == "verifier_exited" and process_command is not None:
            (
                process_samples,
                last_heartbeat,
                matched_count,
                processes_truncated,
                process_command_state,
            ) = _sample_processes(
                process_command,
                process_writer,
                active_processes,
                maximum_processes=MAX_PROCESS_COUNT,
                process_sample_count=process_samples,
                last_heartbeat=last_heartbeat,
                deadline_epoch=deadline_epoch,
            )
        if log_process is not None:
            stopped = _stop_owned_process(
                log_process, deadline_epoch=deadline_epoch
            )
            log_process = None
            if live_log_state == "running":
                live_log_state = "stopped" if stopped else "termination_unconfirmed"
        if process_writer is not None:
            process_writer.flush()
        if simulator_writer is not None:
            simulator_writer.flush()
        if live_log_writer is not None:
            live_log_writer.flush()
        status: dict[str, object] = {
            "schemaVersion": 1,
            "state": "complete",
            "startedAt": started_at,
            "finishedAt": _utc_now(),
            "deadlineEpoch": deadline_epoch,
            "stopReason": stop_reason,
            "runID": str(run_id)[:128],
            "attempt": str(attempt)[:32],
            "requestedDestination": str(requested_destination)[:256],
            "verifierPID": verifier_pid,
            "processLimit": MAX_PROCESS_COUNT,
            "processSamples": process_samples,
        "processLogBytes": process_writer.bytes_written if process_writer else 0,
        "processLogLimitBytes": MAX_PROCESS_LIFECYCLE_BYTES,
        "processLogTruncated": process_writer.truncated if process_writer else False,
            "matchedProcessCount": matched_count,
            "processesTruncated": processes_truncated,
            "processCommandState": process_command_state,
            "simulatorSamples": simulator_samples,
        "simulatorLogBytes": simulator_writer.bytes_written if simulator_writer else 0,
        "simulatorLogLimitBytes": MAX_SIMULATOR_LIFECYCLE_BYTES,
        "simulatorLogTruncated": simulator_writer.truncated if simulator_writer else False,
            "simulatorDeviceCount": simulator_device_count,
            "simulatorCommandState": simulator_command_state,
            "liveLogState": live_log_state,
            "liveLogBytes": live_log_writer.bytes_written if live_log_writer else 0,
            "liveLogLimitBytes": max_log_bytes,
        }
        _write_status_file(stage_fd, status)
        return status
    finally:
        if log_process is not None:
            _stop_owned_process(log_process, deadline_epoch=deadline_epoch)
        for output in (process_file, simulator_file, live_log_file):
            if output is not None:
                output.close()
        os.close(stage_fd)
        os.close(staging_fd)


def _verify_regular_file(parent_fd: int, name: str, maximum_bytes: int) -> int:
    try:
        info = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    except OSError as error:
        raise SamplerProblem(f"reason={name.replace('-', '_')}_stat") from error
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_mode & 0o077
        or info.st_size > maximum_bytes
    ):
        raise SamplerProblem(f"reason={name.replace('-', '_')}_file_invalid")
    return info.st_size


def _append_collection_status(diagnostics_fd: int, outcome: str) -> None:
    flags = os.O_WRONLY | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(COLLECTION_STATUS_NAME, flags, dir_fd=diagnostics_fd)
        try:
            info = os.fstat(descriptor)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.geteuid()
                or info.st_mode & 0o077
            ):
                raise SamplerProblem("reason=collection_status_ownership")
            line = outcome.replace("\n", " ").replace("\r", " ")[:512]
            os.write(descriptor, (line + "\n").encode("utf-8"))
        finally:
            os.close(descriptor)
    except SamplerProblem:
        raise
    except OSError as error:
        raise SamplerProblem("reason=collection_status_write") from error


def publish_lifecycle_capture(
    build_root: Path,
    *,
    finalization_deadline_epoch: float,
) -> dict[str, object]:
    """Move the completed sampler directory into retained run evidence."""
    if finalization_budget_seconds(finalization_deadline_epoch) <= 0:
        raise SamplerProblem("reason=finalization_deadline_expired")
    try:
        root, root_fd = _open_root(build_root)
    except SamplerProblem as error:
        if str(error) == "reason=build_root_open":
            return {"state": "missing", "reason": "build_root_unavailable"}
        raise
    del root
    try:
        try:
            staging_fd = _open_child_directory(root_fd, STAGING_DIRECTORY)
        except SamplerProblem as error:
            if str(error).endswith("_open"):
                return {"state": "missing", "reason": "staging_unavailable"}
            raise
        try:
            try:
                lifecycle_fd = _open_child_directory(staging_fd, LIFECYCLE_DIRECTORY)
            except SamplerProblem as error:
                if str(error).endswith("_open"):
                    return {"state": "missing", "reason": "sampler_output_missing"}
                raise
            try:
                try:
                    evidence_fd = _open_child_directory(root_fd, EVIDENCE_DIRECTORY)
                except SamplerProblem as error:
                    raise SamplerProblem("reason=evidence_directory_missing") from error
                try:
                    diagnostics_fd = _open_child_directory(
                        evidence_fd, DIAGNOSTIC_DIRECTORY
                    )
                    try:
                        file_limits = {
                            PROCESS_LOG_NAME: MAX_PROCESS_LIFECYCLE_BYTES,
                            SIMULATOR_LOG_NAME: MAX_SIMULATOR_LIFECYCLE_BYTES,
                            LIVE_LOG_NAME: MAX_LIVE_LOG_BYTES,
                            STATUS_NAME: MAX_STATUS_BYTES,
                        }
                        file_count = 0
                        total_bytes = 0
                        for name, maximum in file_limits.items():
                            total_bytes += _verify_regular_file(
                                lifecycle_fd, name, maximum
                            )
                            file_count += 1
                        if file_count > MAX_PUBLISHED_FILES or total_bytes > MAX_PUBLISHED_BYTES:
                            raise SamplerProblem("reason=published_evidence_limit")
                        status_fd = os.open(
                            STATUS_NAME,
                            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                            dir_fd=lifecycle_fd,
                        )
                        try:
                            status_document = json.loads(os.read(status_fd, MAX_STATUS_BYTES + 1))
                        finally:
                            os.close(status_fd)
                        if not isinstance(status_document, dict) or status_document.get("schemaVersion") != 1:
                            raise SamplerProblem("reason=sampler_status_invalid")
                        try:
                            os.stat(PUBLISHED_DIRECTORY, dir_fd=diagnostics_fd, follow_symlinks=False)
                        except FileNotFoundError:
                            pass
                        else:
                            raise SamplerProblem("reason=published_directory_already_exists")
                        os.rename(
                            LIFECYCLE_DIRECTORY,
                            PUBLISHED_DIRECTORY,
                            src_dir_fd=staging_fd,
                            dst_dir_fd=diagnostics_fd,
                        )
                        outcome = (
                            f"simulator_lifecycle=published files={file_count} "
                            f"bytes={total_bytes} stop_reason={status_document.get('stopReason', 'unknown')}"
                        )
                        _append_collection_status(diagnostics_fd, outcome)
                        return {
                            "state": "published",
                            "files": file_count,
                            "bytes": total_bytes,
                            "status": status_document,
                        }
                    finally:
                        os.close(diagnostics_fd)
                finally:
                    os.close(evidence_fd)
            finally:
                os.close(lifecycle_fd)
        finally:
            os.close(staging_fd)
    finally:
        os.close(root_fd)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build_root", type=Path)
    parser.add_argument("--deadline-epoch", type=float)
    parser.add_argument("--watch-pid", type=int)
    parser.add_argument("--requested-destination", default="unknown")
    parser.add_argument("--publish-staged", action="store_true")
    parser.add_argument("--finalization-deadline-epoch", type=float)
    arguments = parser.parse_args()
    try:
        if arguments.publish_staged:
            if arguments.finalization_deadline_epoch is None:
                parser.error("--publish-staged requires --finalization-deadline-epoch")
            result = publish_lifecycle_capture(
                arguments.build_root,
                finalization_deadline_epoch=arguments.finalization_deadline_epoch,
            )
        else:
            if arguments.deadline_epoch is None:
                parser.error("collection requires --deadline-epoch")
            stopped = threading.Event()
            previous_handlers: dict[int, object] = {}
            for signal_number in (signal.SIGINT, signal.SIGTERM):
                previous_handlers[signal_number] = signal.getsignal(signal_number)
                signal.signal(signal_number, lambda _signum, _frame: stopped.set())
            try:
                result = collect_lifecycle(
                    arguments.build_root,
                    deadline_epoch=arguments.deadline_epoch,
                    verifier_pid=arguments.watch_pid,
                    requested_destination=arguments.requested_destination,
                    run_id=os.environ.get("GITHUB_RUN_ID", "unknown"),
                    attempt=os.environ.get("GITHUB_RUN_ATTEMPT", "unknown"),
                    stop_event=stopped,
                )
            finally:
                for signal_number, previous in previous_handlers.items():
                    signal.signal(signal_number, previous)
        print(json.dumps(result, sort_keys=True))
        return 0
    except SamplerProblem as error:
        print(f"::warning::simulator_lifecycle_capture={error}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
