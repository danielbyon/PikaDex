"""Collect optional hosted diagnostics for the canonical simulator failure."""

import argparse
from contextlib import ExitStack, closing
import datetime as dt
import json
import os
from pathlib import Path
import re
import select
import signal
import stat
import subprocess
import sys
import time
import uuid

UTC = dt.timezone.utc
MIB = 1024 * 1024
DIAGNOSTICS = "hosted-simulator-diagnostics"
ROOT_MARKER = b"PikaDex A2 verification runner owns this directory.\n"
SUITES = ("Modules", "PokedexTests", "PokedexConcurrencyTests", "UserJourneyUITests")
SIMULATOR_GATES = {"disposable_simulator_provision", "disposable_simulator_cleanup"} | {
    f"{action}_{suite}"
    for action in ("enumerate", "execute")
    for suite in SUITES
    if not (action == "enumerate" and suite == "Modules")
}
PROCESS_PATTERN = re.compile(r"simctl|simulator|launchd_sim|xctest|testmanagerd|xcodebuild|pikadex|pokedex|modules", re.I)
LOG_PREDICATE = (
    'subsystem BEGINSWITH[c] "com.apple.CoreSimulator" OR process CONTAINS[c] "Simulator" '
    'OR process == "launchd_sim" OR process == "simctl" OR process == "xctest" '
    'OR process == "testmanagerd" OR process == "xcodebuild" OR process == "Modules" '
    'OR process CONTAINS[c] "Pokedex" OR process CONTAINS[c] "PikaDex"'
)
SAFE_READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


class CaptureProblem(Exception):
    """A diagnostic directory could not be safely opened."""


def _directory_flags():
    directory = getattr(os, "O_DIRECTORY", 0)
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    if not directory or not nofollow:
        raise CaptureProblem("inspection_failed reason=no_follow_directory_support")
    return os.O_RDONLY | directory | nofollow


def _same_identity(first, second):
    return (first.st_dev, first.st_ino) == (second.st_dev, second.st_ino)


def _open_build_root(build_root):
    root = Path(os.path.abspath(build_root))
    try:
        before = os.lstat(root)
        if stat.S_ISLNK(before.st_mode) or not stat.S_ISDIR(before.st_mode):
            raise CaptureProblem("inspection_failed reason=build_root_not_directory")
        descriptor = os.open(root, _directory_flags())
        after = os.fstat(descriptor)
        if not _same_identity(before, after):
            os.close(descriptor)
            raise CaptureProblem("inspection_failed reason=build_root_replaced")
        return root, descriptor
    except CaptureProblem:
        raise
    except FileNotFoundError as error:
        raise CaptureProblem("missing reason=build_root_missing") from error
    except OSError as error:
        raise CaptureProblem("inspection_failed reason=build_root_open") from error


def _open_child_directory(
    parent_fd,
    name,
    *,
    missing_reason="directory_missing",
    failure_reason="directory_open",
):
    try:
        before = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        if stat.S_ISLNK(before.st_mode):
            raise CaptureProblem(f"inspection_failed reason={failure_reason}_symlink")
        if not stat.S_ISDIR(before.st_mode):
            raise CaptureProblem(f"inspection_failed reason={failure_reason}_not_directory")
        descriptor = os.open(name, _directory_flags(), dir_fd=parent_fd)
        after = os.fstat(descriptor)
        if not _same_identity(before, after):
            os.close(descriptor)
            raise CaptureProblem(f"inspection_failed reason={failure_reason}_replaced")
        return descriptor
    except CaptureProblem:
        raise
    except FileNotFoundError as error:
        raise CaptureProblem(f"missing reason={missing_reason}") from error
    except OSError as error:
        raise CaptureProblem(f"inspection_failed reason={failure_reason}") from error


def _open_directory_chain(build_root, components, *, create=False):
    _root, descriptor = _open_build_root(build_root)
    try:
        for component in components:
            if create:
                try:
                    os.mkdir(component, 0o700, dir_fd=descriptor)
                except FileExistsError:
                    pass
                except OSError as error:
                    raise CaptureProblem("copy_failed reason=artifact_directory_create") from error
            child = _open_child_directory(
                descriptor,
                component,
                missing_reason=f"{component}_directory_missing",
                failure_reason=component.replace("-", "_") + "_directory",
            )
            os.close(descriptor)
            descriptor = child
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def failure_windows(start, end, now):
    terminal_start = max(start - dt.timedelta(seconds=15), end - dt.timedelta(seconds=45))
    terminal = terminal_start, min(now, end + dt.timedelta(seconds=15))
    context = max(start - dt.timedelta(seconds=15), end - dt.timedelta(seconds=210)), terminal_start
    return terminal, context


def _observe_process_exit(process, deadline):
    """Observe exit without releasing the PID used to address the owned process group."""
    try:
        with closing(select.kqueue()) as queue:
            event = select.kevent(process.pid, filter=select.KQ_FILTER_PROC, flags=select.KQ_EV_ADD,
                                  fflags=select.KQ_NOTE_EXIT)
            if not queue.control([event], 1, max(0, deadline - time.monotonic())):
                return False
    except ProcessLookupError:
        # The unreaped process already exited before the observer was registered.
        pass
    return True


def capture_tail(command, timeout, limit):
    """Keep the newest bytes and bound reads even when a subprocess holds its pipe open."""
    tail = bytearray()
    total = 0
    leading_partial = False
    outcome = "completed"
    returncode = None
    deadline = time.monotonic() + timeout
    read_deadline = deadline - min(0.2, timeout / 4)
    process = None
    try:
        process = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, start_new_session=True,
        )
        with process.stdout as output:
            while True:
                remaining = read_deadline - time.monotonic()
                if remaining <= 0 or not select.select([output], [], [], remaining)[0]:
                    raise subprocess.TimeoutExpired(command, timeout)
                chunk = os.read(output.fileno(), 64 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                tail.extend(chunk)
                if len(tail) > limit:
                    leading_partial = tail[-limit - 1] != 10
                    del tail[:-limit]
        if not _observe_process_exit(process, read_deadline):
            raise subprocess.TimeoutExpired(command, timeout)
    except subprocess.TimeoutExpired:
        outcome = "timed_out"
    except OSError as error:
        outcome = "launch_error" if process is None else "read_failed"
        print(f"::warning::Simulator diagnostic command unavailable ({type(error).__name__})", file=sys.stderr)
    finally:
        if process is not None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except PermissionError:
                if outcome != "completed":
                    print("::warning::Diagnostic process group could not be signaled", file=sys.stderr)
            try:
                returncode = process.wait(timeout=min(0.25, max(0, deadline - time.monotonic())))
            except subprocess.TimeoutExpired:
                if outcome == "completed":
                    outcome = "reap_unavailable"
    if outcome == "completed" and returncode:
        outcome = "command_failed"
    truncated = total > limit
    if truncated and leading_partial:
        newline = tail.find(b"\n")
        if 0 <= newline < len(tail) - 1:
            del tail[:newline + 1]
    return bytes(tail), {
        "outcome": outcome, "exitCode": returncode, "bytesObserved": total,
        "bytesRetained": len(tail), "truncated": truncated,
        "partial": truncated or outcome != "completed",
    }


def _private(info):
    return info.st_uid == os.getuid() and not info.st_mode & 0o022


def _read(directory, name, limit):
    with os.fdopen(os.open(name, SAFE_READ, dir_fd=directory), "rb") as source:
        info = os.fstat(source.fileno())
        if not _private(info) or not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError(f"Unsafe or oversized diagnostic input: {name}")
        contents = source.read(limit + 1)
        if len(contents) > limit:
            raise ValueError(f"Oversized diagnostic input: {name}")
        return contents


def _read_json(directory, name):
    value = json.loads(_read(directory, name, MIB))
    if not isinstance(value, dict):
        raise ValueError(f"Expected diagnostic object: {name}")
    return value


def _write(directory, name, contents):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    with os.fdopen(os.open(name, flags, 0o600, dir_fd=directory), "wb") as output:
        output.write(contents)


def _utc(value):
    try:
        stamp = dt.datetime.fromisoformat(value)
        if stamp.utcoffset() == dt.timedelta(0):
            return stamp
    except (TypeError, ValueError):
        pass
    return None


def select_failure(manifest, now, *, require_finalized=False):
    failure = manifest.get("firstFailure")
    if failure is None and manifest.get("runState") in {"passed", "in_progress"}:
        return None
    if not isinstance(failure, dict):
        raise ValueError("Missing or malformed canonical failure")
    gate = failure.get("gate")
    if not isinstance(gate, str):
        raise ValueError("Malformed canonical gate identity")
    if gate not in SIMULATOR_GATES:
        return None
    record = manifest["gates"][gate]
    code = failure.get("exitCode")
    kind = failure.get("failureKind")
    if (record.get("status") != "failed" or type(code) is not int or code == 0
            or not isinstance(kind, str) or not kind
            or (code, kind) != (record.get("exitCode"), record.get("failureKind"))):
        raise ValueError("Failure and gate records disagree")
    run_start = _utc(manifest.get("startedAt"))
    start = _utc(record.get("startedAt"))
    end = _utc(record.get("finishedAt"))
    if not run_start or not start or not run_start <= start <= now or now - run_start > dt.timedelta(minutes=90):
        raise ValueError("Missing, stale or invalid gate start")
    if require_finalized and manifest.get("runState") != "failed":
        raise ValueError("Historical capture requires a terminal failed run")
    run_end = _utc(manifest.get("finishedAt"))
    if (require_finalized or manifest.get("finishedAt") is not None) and (
        not run_end or not start <= run_end <= now
    ):
        raise ValueError("Invalid canonical run completion")
    upper_bound = run_end or now
    source = "gate_completion"
    if end is None:
        if record.get("finishedAt") is not None:
            raise ValueError("Malformed gate completion")
        match = []
        # The command must identify the same failure, not a later recovery command.
        message = failure.get("message")
        for command in record.get("simulatorCommands", []):
            began = _utc(command.get("startedAt"))
            completed = _utc(command.get("finishedAt"))
            args = command.get("command")
            if (not began or not completed or not start <= began <= completed <= now
                    or not isinstance(args, list) or args[:2] != ["/usr/bin/xcrun", "simctl"]
                    or not all(isinstance(arg, str) for arg in args) or not isinstance(message, str)
                    or kind != "infrastructure_unavailable"):
                continue
            if args[-1] == "<redacted>":
                ownership = manifest.get("uiSimulatorOwnership") or {}
                token = ownership.get("ownerToken")
                if (len(args) != 8 or args[2] != "spawn"
                        or args[4:7] != ["launchctl", "setenv", "PIKADEX_TEST_PROFILE_TOKEN"]
                        or args[3] != ownership.get("deviceIdentifier") or not isinstance(token, str)):
                    continue
                try:
                    uuid.UUID(token)
                except ValueError:
                    continue
                args = [*args[:-1], token]
            timeout_args = repr(args) in message
            exit_args = " ".join(args) in message
            timeout = command.get("timeoutSeconds")
            child_status = command.get("exitCode")
            if (command.get("outcome") == "timed_out" and code == 2 and child_status is None
                    and type(timeout) is int and timeout > 0 and timeout_args
                    and "TimeoutExpired" in message):
                match.append(completed)
            elif (command.get("outcome") == "completed" and type(child_status) is int and child_status == code
                    and exit_args and "exited with status" in message):
                match.append(completed)
        if len(match) != 1:
            raise ValueError("No unique command completion matches the failure")
        end, = match
        source = "command_completion"
    if not start <= end <= upper_bound:
        raise ValueError("Gate completion contradicts the timeline")
    return gate, record, start, end, source


def _validate_identity(evidence, manifest, status, head, tree):
    keys = {
        "runId": ("GITHUB_RUN_ID", "workflow_run_id"),
        "runAttempt": ("GITHUB_RUN_ATTEMPT", "workflow_run_attempt"),
        "workflowSha": ("GITHUB_WORKFLOW_SHA", "workflow_file_sha"),
        "workflowRef": ("GITHUB_WORKFLOW_REF", "workflow_ref"),
    }
    identity = {key: os.environ.get(env) for key, (env, _) in keys.items()}
    if (not all(identity.values()) or identity != manifest.get("workflowIdentity")
            or any(identity[key] != status.get(field) for key, (_, field) in keys.items())
            or status.get("checkout_commit") != head or status.get("checkout_tree") != tree
            or not all(re.fullmatch(r"[0-9a-f]{40}", value) for value in (head, tree))):
        raise ValueError("Workflow or checkout identity mismatch")
    handoff = _read_json(evidence, "stage-handoff.json")
    if handoff.get("workflow") != identity or (
        handoff["repository"].get("head"), handoff["repository"].get("tree")
    ) != (head, tree):
        raise ValueError("Canonical stage handoff identity mismatch")
    return identity


def _verified_simulator(root, evidence, manifest, gate_record):
    observation = gate_record.get("simulatorObservation") or {}
    device = observation.get("device")
    if not isinstance(device, dict):
        return {"outcome": "unavailable"}
    identifier = str(uuid.UUID(device["identifier"]))
    if not all(isinstance(device.get(key), str) and device[key] for key in ("name", "runtime", "deviceTypeIdentifier")):
        raise ValueError("Incomplete simulator identity")
    if observation.get("kind") == "base":
        expected = _read_json(evidence, "stage-handoff.json").get("simulator")
        if device != expected:
            raise ValueError("Base simulator does not match the stage handoff")
        return observation
    if observation.get("kind") != "disposable":
        raise ValueError("Invalid simulator observation")
    summary = manifest.get("uiSimulatorOwnership") or {}
    if summary.get("path") != "inventory/ui-simulator-ownership.json":
        raise ValueError("Missing ownership evidence")
    inventory = _open_directory_chain(root, ("evidence", "inventory"))
    try:
        ownership = _read_json(inventory, "ui-simulator-ownership.json")
    finally:
        os.close(inventory)
    if (ownership.get("workflowIdentity") != manifest["workflowIdentity"]
            or ownership.get("verificationRoot") != str(root)
            or ownership.get("schemaVersion") != 2 or not summary.get("ownerToken")
            or ownership.get("ownerToken") != summary["ownerToken"]
            or ownership.get("state") != summary.get("state")
            or str(uuid.UUID(ownership.get("deviceIdentifier"))) != identifier
            or str(uuid.UUID(summary.get("deviceIdentifier"))) != identifier
            or ownership.get("device") != device):
        raise ValueError("Disposable simulator ownership does not match this failure")
    return {**observation, "finalOwnershipState": ownership["state"]}


def _crash_reports(directory, start, end, deadline):
    """Copy only bounded, regular reports whose modification time falls in the failure window."""
    source = Path.home() / "Library" / "Logs" / "DiagnosticReports"
    if source.resolve() != source:
        return {"outcome": "unsafe_path"}
    candidates = []
    truncated = False
    with os.scandir(source) as entries:
        for index, entry in enumerate(entries):
            if index >= 2048 or time.monotonic() >= deadline:
                truncated = True
                break
            if Path(entry.name).suffix not in {".ips", ".crash"} or not PROCESS_PATTERN.search(entry.name):
                continue
            info = entry.stat(follow_symlinks=False)
            if stat.S_ISREG(info.st_mode) and start.timestamp() <= info.st_mtime <= end.timestamp():
                candidates.append((info.st_mtime, entry.name))
    total = 0
    copied = []
    skipped = 0
    if candidates:
        os.mkdir("crash-reports", 0o700, dir_fd=directory)
        destination = os.open("crash-reports", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
        original = os.open(source, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for _, name in sorted(candidates, reverse=True):
                if len(copied) >= 8 or time.monotonic() >= deadline:
                    truncated = True
                    break
                try:
                    data = _read(original, name, min(2 * MIB, 8 * MIB - total))
                    if time.monotonic() >= deadline:
                        truncated = True
                        break
                    _write(destination, name, data)
                except (OSError, ValueError):
                    skipped += 1
                    continue
                copied.append(name)
                total += len(data)
        finally:
            os.close(original)
            os.close(destination)
    return {"outcome": "partial" if truncated or skipped else "completed", "truncated": truncated,
            "reports": copied, "bytesRetained": total, "skipped": skipped}


def matching_snapshot(snapshot, report, failure_end):
    observed = _utc(snapshot.get("observedAt"))
    cleanup_start = _utc((report.get("cleanup") or {}).get("startedAt"))
    capture = snapshot.get("processCapture")
    if (snapshot.get("firstFailure") == report["firstFailure"]
            and snapshot.get("workflow") == report["workflow"]
            and snapshot.get("checkout") == report["checkout"]
            and _utc(snapshot.get("finishedAt")) == failure_end
            and observed and cleanup_start and failure_end <= observed <= cleanup_start
            and isinstance(capture, dict)):
        return capture
    return "unavailable"


def collect(mode, root, head, tree):
    deadline = time.monotonic() + (3 if mode == "snapshot" else 35)
    report = {"outcome": "unavailable", "mode": mode}
    with ExitStack() as stack:
        folder = _open_directory_chain(root, ())
        stack.callback(os.close, folder)
        if _read(folder, ".pokedex-release-verification", 256) != ROOT_MARKER or not _private(os.fstat(folder)):
            raise ValueError("Unowned verification root")
        evidence = _open_directory_chain(root, ("evidence",))
        stack.callback(os.close, evidence)
        directory = _open_directory_chain(root, ("evidence", DIAGNOSTICS))
        stack.callback(os.close, directory)
        if not all(_private(os.fstat(item)) for item in (evidence, directory)):
            raise ValueError("Unowned diagnostic directory")
        try:
            status = dict(
                line.split("=", 1) for line in _read(directory, "collection-status.txt", 32 * 1024).decode().splitlines()
                if "=" in line and "\t" not in line
            )
            manifest = _read_json(evidence, "manifest.json")
            now = dt.datetime.now(UTC)
            selection = select_failure(manifest, now, require_finalized=mode == "collect")
            if selection is None:
                report["outcome"] = "not_applicable"
                return
            gate, record, start, end, anchor = selection
            identity = _validate_identity(evidence, manifest, status, head, tree)
            report.update(
                workflow=identity, checkout={"head": head, "tree": tree},
                firstFailure={key: manifest["firstFailure"][key] for key in ("gate", "exitCode", "failureKind")},
                startedAt=start.isoformat(), finishedAt=end.isoformat(), anchor=anchor,
                cleanup=manifest["gates"].get("disposable_simulator_cleanup"),
            )
            # Avoid duplicating command metadata and arbitrary failure message in the sidecar.
            if report["cleanup"] is not None:
                report["cleanup"] = {
                    key: report["cleanup"].get(key)
                    for key in ("status", "exitCode", "failureKind", "startedAt", "finishedAt")
                }
            if mode == "snapshot" and gate == "disposable_simulator_cleanup":
                report["outcome"] = "not_applicable"
                return
            try:
                report["simulator"] = _verified_simulator(root, evidence, manifest, record)
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
                report["simulator"] = {"outcome": "unavailable", "reason": str(error)[:200]}
            if mode == "snapshot":
                command = ["/bin/ps", "-A", "-o", "pid,ppid,state,etime,%cpu,%mem,comm"]
                output, result = capture_tail(command, max(0, deadline - time.monotonic()), 256 * 1024)
                lines = output.splitlines(keepends=True)
                heading = lines[:1] if not result["truncated"] else []
                interest = [line for line in lines[len(heading):] if PROCESS_PATTERN.search(line.decode(errors="replace"))]
                retained = b"".join(heading + interest)
                _write(directory, "related-processes.log", retained)
                result["bytesPublished"] = len(retained)
                outcome = "partial" if result["truncated"] else result["outcome"]
                report.update(outcome=outcome, processCapture=result, observedAt=now.isoformat())
                return

            report["preCleanupSnapshot"] = "unavailable"
            if gate == "disposable_simulator_cleanup":
                report["preCleanupSnapshot"] = "not_applicable"
            else:
                try:
                    snapshot = _read_json(directory, "process-snapshot.json")
                    report["preCleanupSnapshot"] = matching_snapshot(snapshot, report, end)
                except (OSError, ValueError):
                    pass
            terminal, context = failure_windows(start, end, now)
            report["queries"] = {}
            for label, (lower, upper) in (("terminal", terminal), ("context", context)):
                query = {"start": lower.isoformat(), "end": upper.isoformat()}
                report["queries"][label] = query
                remaining = deadline - time.monotonic()
                if remaining <= 0 or lower >= upper:
                    query["outcome"] = "unavailable"
                    continue
                command = [
                    "/usr/bin/log", "show", "--start", f"@{int(lower.timestamp())}",
                    "--end", f"@{int(upper.timestamp())}", "--timezone", "UTC",
                    "--style", "compact", "--info", "--predicate", LOG_PREDICATE,
                ]
                output, result = capture_tail(command, min(12, remaining), 4 * MIB)
                query.update(result)
                _write(directory, f"unified-log-{label}.log", output)
            try:
                report["crashReports"] = _crash_reports(directory, context[0], terminal[1], deadline - 0.5)
            except TimeoutError:
                report["crashReports"] = {"outcome": "timed_out"}
            except (OSError, ValueError) as error:
                report["crashReports"] = {"outcome": "unavailable", "reason": str(error)[:200]}
            complete_logs = all(
                query.get("outcome") == "completed" and not query.get("partial")
                for query in report["queries"].values()
            )
            report["outcome"] = (
                "completed" if complete_logs and report["crashReports"]["outcome"] == "completed" else "partial"
            )
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            report.update(outcome="unavailable", reason=str(error)[:400])
        finally:
            name = "process-snapshot.json" if mode == "snapshot" else "failure-capture.json"
            _write(directory, name, (json.dumps(report, indent=2) + "\n").encode())
            if report["outcome"] not in {"completed", "not_applicable"}:
                print(f"::warning::Optional simulator diagnostics {mode}: {report['outcome']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("snapshot", "collect"))
    parser.add_argument("root", type=Path)
    parser.add_argument("head")
    parser.add_argument("tree")
    args = parser.parse_args()
    def expire(_signum, _frame):
        raise TimeoutError("Simulator diagnostic deadline reached")

    signal.signal(signal.SIGALRM, expire)
    signal.setitimer(signal.ITIMER_REAL, 3 if args.mode == "snapshot" else 35)
    try:
        if not args.root.is_absolute() or args.root.resolve() != args.root:
            raise ValueError("Verification root must be an absolute, non-symlink path")
        collect(args.mode, args.root, args.head, args.tree)
    except Exception as error:
        print(f"::warning::Optional simulator diagnostics unavailable ({type(error).__name__})", file=sys.stderr)
        return 1
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
