"""Run the cache-aware CI stages while preserving release-verification evidence."""
from __future__ import annotations

import hashlib
import json
import errno
import os
from pathlib import Path
import stat
import subprocess
import sys

if __package__:
    from . import catalog_cache
    from . import release_verification as release
else:
    import catalog_cache
    import release_verification as release


STAGE_STATE_SCHEMA_VERSION = 1
STAGE_HANDOFF_SCHEMA_VERSION = 1
TASK_NAME = "PikaDex Issue #48 CI catalog cache verification"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical_sha256(value: object) -> str:
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return _sha256_bytes(data)


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes"}


class CICatalogVerificationRunner(release.VerificationRunner):
    """Carry one task-bound CI run through fingerprint, catalog, and app stages."""

    task_name = TASK_NAME

    def __init__(self) -> None:
        super().__init__()
        self.stage_state_path = self.evidence / "stage-state.json"
        self.cache_fingerprint: dict | None = None
        self.cache_restore: dict = {}
        self.cache_decision: dict = {}
        self.cache_save_eligible = False
        self.stage_handoff: dict | None = None

    def _planned_gate_names(self) -> list[str]:
        return super()._planned_gate_names() + [
            "catalog_fingerprint",
            "stage_handoff_write",
            "stage_handoff_validation",
        ]

    @property
    def cache_payload(self) -> Path:
        return release.REPOSITORY_ROOT / catalog_cache.CACHE_PAYLOAD_RELATIVE_PATH

    def _workflow_identity(self) -> dict:
        return {
            "runId": os.environ.get("GITHUB_RUN_ID") or None,
            "runAttempt": os.environ.get("GITHUB_RUN_ATTEMPT") or None,
        }

    def _repository_state(self) -> dict:
        root = release.REPOSITORY_ROOT

        def git_output(arguments: list[str], *, binary: bool = False):
            completed = subprocess.run(
                ["/usr/bin/git", "-C", str(root), *arguments],
                capture_output=True,
                check=False,
            )
            if completed.returncode:
                message = completed.stderr.decode("utf-8", errors="replace").strip()
                raise release.VerificationError(f"Could not bind verification stage to Git state: {message}")
            return completed.stdout if binary else completed.stdout.decode("utf-8").strip()

        head = git_output(["rev-parse", "HEAD"])
        tree = git_output(["rev-parse", "HEAD^{tree}"])
        tracked_diff = git_output(["diff", "--binary", "HEAD", "--"], binary=True)
        untracked_output = git_output(["ls-files", "--others", "--exclude-standard", "-z"], binary=True)
        untracked = []
        for encoded_path in untracked_output.split(b"\0"):
            if not encoded_path:
                continue
            relative = os.fsdecode(encoded_path)
            path = root / relative
            if path.is_symlink():
                identity = {"path": relative, "type": "symlink", "target": os.readlink(path)}
            elif path.is_file():
                identity = {"path": relative, "type": "file", "sha256": release.sha256_file(path)}
            elif path.is_dir():
                identity = {"path": relative, "type": "directory"}
            else:
                identity = {"path": relative, "type": "missing"}
            untracked.append(identity)
        untracked.sort(key=lambda item: item["path"])
        return {
            "head": head,
            "tree": tree,
            "trackedDiffSha256": _sha256_bytes(tracked_diff),
            "untracked": untracked,
            "untrackedSha256": _canonical_sha256(untracked),
        }

    def _toolchain_fingerprint_fields(self) -> dict[str, str]:
        try:
            values = json.loads((self.evidence / "toolchain.json").read_text(encoding="utf-8"))
            fields = {
                "xcode": values["xcode"],
                "swift": values["swift"],
                "macOSVersion": values["macOS"],
                "macOSSDK": values["macOSSDK"],
                "architecture": values["architecture"],
            }
        except (OSError, UnicodeError, json.JSONDecodeError, KeyError, TypeError) as error:
            raise release.VerificationError(f"Could not construct catalog fingerprint toolchain identity: {error}") from error
        return fields

    def _capture_catalog_fingerprint(self, log: Path) -> None:
        fingerprint = catalog_cache.build_catalog_fingerprint(
            release.REPOSITORY_ROOT,
            self._toolchain_fingerprint_fields(),
            environment=os.environ,
        )
        forced = _truthy(os.environ.get("PIKADEX_CACHE_FORCED"))
        cache_staging = {"status": "bypassed" if forced else "ready"}
        cache_usable = False
        if not forced:
            try:
                catalog_cache.prepare_cache_staging(release.REPOSITORY_ROOT)
                cache_usable = True
            except catalog_cache.CacheStagingUnavailable as error:
                cache_staging = {"status": "unavailable", "reason": str(error)}
        record = {
            "schemaVersion": 1,
            "key": fingerprint["key"],
            "sha256": fingerprint["sha256"],
            "identity": fingerprint["identity"],
            "cachePayloadRelativePath": catalog_cache.CACHE_PAYLOAD_RELATIVE_PATH,
            "cacheStaging": cache_staging,
            "cacheUsable": cache_usable,
        }
        release.atomic_json(self.evidence / "cache-fingerprint.json", record)
        self.cache_fingerprint = record
        with log.open("a", encoding="utf-8") as output:
            output.write(f"catalog cache key: {record['key']}\n")
            output.write(f"catalog fingerprint sha256: {record['sha256']}\n")
            output.write(f"stable cache path: {record['cachePayloadRelativePath']}\n")
            output.write(f"cache staging: {cache_staging['status']}\n")
        output_path = os.environ.get("GITHUB_OUTPUT")
        if output_path:
            with Path(output_path).open("a", encoding="utf-8") as output:
                output.write(f"key={record['key']}\n")
                output.write(f"cache_usable={'true' if cache_usable else 'false'}\n")
        self.provenance["catalogFingerprint"] = {
            "path": "cache-fingerprint.json",
            "key": record["key"],
            "sha256": record["sha256"],
            "cachePayloadRelativePath": record["cachePayloadRelativePath"],
            "cacheStaging": cache_staging,
            "cacheUsable": cache_usable,
        }
        release.atomic_json(self.evidence / "provenance.json", self.provenance)

    def _save_stage_state(self) -> None:
        if not self.evidence.is_dir() or self.evidence.is_symlink():
            return
        state = {
            "schemaVersion": STAGE_STATE_SCHEMA_VERSION,
            "task": TASK_NAME,
            "runnerRoot": str(self.root),
            "workflow": self._workflow_identity(),
            "gateNames": self.gate_names,
            "gates": self.gates,
            "suiteRecords": self.suite_records,
            "firstFailure": self.first_failure,
            "manifest": self.manifest,
            "provenance": self.provenance,
            "sourceDatabaseSnapshot": self.source_database_snapshot,
            "initialLockSha": self.initial_lock_sha,
            "initialWorkspaceLock": self.initial_workspace_lock,
            "simulatorDestination": self.simulator_destination,
            "simulatorInfo": self.simulator_info,
            "cacheFingerprint": self.cache_fingerprint,
            "cacheRestore": self.cache_restore,
            "cacheDecision": self.cache_decision,
            "cacheSaveEligible": self.cache_save_eligible,
            "stageHandoff": self.stage_handoff,
        }
        release.atomic_json(self.stage_state_path, state)

    def _record_stage_error(self, stage: str, error: Exception) -> None:
        if self.first_failure is None:
            disk_full = isinstance(error, OSError) and error.errno == errno.ENOSPC
            self.first_failure = {
                "gate": f"stage_{stage}",
                "exitCode": 28 if disk_full else 2,
                "failureKind": "disk_exhaustion" if disk_full else "runner_error",
                "message": f"{type(error).__name__}: {error}",
            }
        if self.evidence.is_dir() and not self.evidence.is_symlink():
            self.manifest["initializationState"] = "failed" if stage == "prepare" else self.manifest.get("initializationState")
            self.manifest["firstFailure"] = self.first_failure
            self._write_manifest()
            try:
                self._save_stage_state()
            except OSError:
                pass

    def _load_stage_state(self) -> None:
        self._validate_root()
        manifest_path = self.evidence / "manifest.json"
        for path in (self.root_marker, self.evidence, self.work, self.stage_state_path, manifest_path):
            if path.is_symlink():
                raise release.VerificationError(f"Refusing a symbolic-link stage handoff path: {path}")
        if not self.root_marker.is_file() or not self.evidence.is_dir() or not self.work.is_dir():
            raise release.VerificationError("Catalog verification stage evidence or work directory is missing")
        try:
            state = json.loads(self.stage_state_path.read_text(encoding="utf-8"))
            current_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise release.VerificationError(f"Catalog verification stage state is unreadable: {error}") from error
        if (
            not isinstance(state, dict)
            or state.get("schemaVersion") != STAGE_STATE_SCHEMA_VERSION
            or state.get("task") != TASK_NAME
            or state.get("runnerRoot") != str(self.root)
            or state.get("workflow") != self._workflow_identity()
            or state.get("gateNames") != self.gate_names
            or not isinstance(current_manifest, dict)
            or current_manifest.get("workflowIdentity") != self._workflow_identity()
        ):
            raise release.VerificationError("Catalog verification stage state does not match this run and attempt")
        if not isinstance(state.get("gates"), dict) or not isinstance(state.get("suiteRecords"), dict):
            raise release.VerificationError("Catalog verification stage state has invalid gate or suite records")
        state_manifest = state.get("manifest")
        if not isinstance(state_manifest, dict):
            raise release.VerificationError("Catalog verification stage state has no valid manifest snapshot")

        self.gates = dict(state["gates"])
        disk_gates = current_manifest.get("gates", {})
        if not isinstance(disk_gates, dict):
            raise release.VerificationError("Retained manifest has invalid gate records")
        self.first_failure = state.get("firstFailure") or current_manifest.get("firstFailure")
        for name in self.gate_names:
            disk_record = disk_gates.get(name)
            state_record = self.gates.get(name)
            if not isinstance(disk_record, dict):
                continue
            disk_status = disk_record.get("status")
            state_status = state_record.get("status") if isinstance(state_record, dict) else None
            if disk_status == "running":
                interrupted = dict(disk_record)
                interrupted.update(
                    {
                        "status": "failed",
                        "exitCode": 2,
                        "failureKind": "runner_interrupted",
                        "failure": "The verifier process stopped while this gate was running",
                    }
                )
                self.gates[name] = interrupted
                if self.first_failure is None:
                    self.first_failure = {
                        "gate": name,
                        "exitCode": 2,
                        "failureKind": "runner_interrupted",
                        "message": interrupted["failure"],
                    }
            elif disk_status in {"passed", "failed"} and disk_status != state_status:
                self.gates[name] = dict(disk_record)
                if disk_status == "failed" and self.first_failure is None:
                    self.first_failure = {
                        "gate": name,
                        "exitCode": int(disk_record.get("exitCode") or 2),
                        "failureKind": disk_record.get("failureKind") or "runner_error",
                        "message": disk_record.get("failure") or "Gate failed before stage state was saved",
                    }

        self.suite_records = dict(state["suiteRecords"])
        disk_suites = current_manifest.get("suites", {})
        if isinstance(disk_suites, dict):
            self.suite_records.update(disk_suites)
        self.manifest = dict(state_manifest)
        self.manifest.update(current_manifest)
        self.manifest["gates"] = self.gates
        self.manifest["suites"] = self.suite_records
        self.manifest["firstFailure"] = self.first_failure
        self.provenance = state["provenance"]
        self.source_database_snapshot = state["sourceDatabaseSnapshot"]
        self.initial_lock_sha = state["initialLockSha"]
        self.initial_workspace_lock = state["initialWorkspaceLock"]
        self.simulator_destination = state["simulatorDestination"]
        self.simulator_info = state["simulatorInfo"]
        self.cache_fingerprint = state["cacheFingerprint"]
        self.cache_restore = state["cacheRestore"]
        self.cache_decision = state["cacheDecision"]
        self.cache_save_eligible = bool(state["cacheSaveEligible"])
        self.stage_handoff = state["stageHandoff"]
        toolchain_path = self.evidence / "toolchain.json"
        if toolchain_path.is_file() and not toolchain_path.is_symlink():
            try:
                self.simulator_info = json.loads(toolchain_path.read_text(encoding="utf-8")).get("simulator", {})
            except (OSError, UnicodeError, json.JSONDecodeError):
                pass
        retained_files = (
            ("cache-fingerprint.json", "cache_fingerprint"),
            ("cache-restore-observation.json", "cache_restore"),
            ("cache-decision.json", "cache_decision"),
            ("stage-handoff.json", "stage_handoff"),
        )
        for filename, attribute in retained_files:
            path = self.evidence / filename
            if path.is_file() and not path.is_symlink():
                try:
                    setattr(self, attribute, json.loads(path.read_text(encoding="utf-8")))
                except (OSError, UnicodeError, json.JSONDecodeError):
                    pass
        if self.first_failure is not None:
            self.manifest["firstFailure"] = self.first_failure
        self.manifest["gates"] = self.gates
        self.manifest["suites"] = self.suite_records

    def _initialize_failure_evidence(self, reason: str) -> None:
        self._validate_root()
        if self.evidence.is_symlink() or (self.evidence.exists() and not self.evidence.is_dir()):
            raise release.VerificationError(f"Cannot preserve evidence at unsafe path: {self.evidence}")
        existing_evidence = self.evidence.exists()
        if existing_evidence and not self._has_only_current_run_diagnostics():
            failure_path = self.evidence / "finalization-failure.json"
            if failure_path.is_symlink() or failure_path.exists():
                raise release.VerificationError(
                    f"Refusing to replace existing finalization evidence: {failure_path}"
                )
            release.atomic_json(
                failure_path,
                {
                    "schemaVersion": 1,
                    "workflow": self._workflow_identity(),
                    "reason": reason,
                    "recordedAt": release.utc_now(),
                },
            )
            raise release.VerificationError(
                f"Existing evidence was preserved; recovery failed: {reason}"
            )

        self.root.mkdir(parents=True, exist_ok=True)
        self._validate_root()
        if self.root_marker.is_symlink():
            raise release.VerificationError(f"Verification root marker is a symbolic link: {self.root_marker}")
        try:
            with self.root_marker.open("x", encoding="utf-8") as marker:
                marker.write("PikaDex A2 verification runner owns this directory.\n")
        except FileExistsError:
            pass
        marker_information = self.root_marker.lstat()
        if (
            not stat.S_ISREG(marker_information.st_mode)
            or marker_information.st_uid != os.getuid()
            or marker_information.st_mode & 0o022
        ):
            raise release.VerificationError(f"Verification root ownership marker is unsafe: {self.root_marker}")
        if self.root_marker.read_text(encoding="utf-8") != "PikaDex A2 verification runner owns this directory.\n":
            raise release.VerificationError(f"Verification root ownership marker is invalid: {self.root_marker}")
        self.evidence.mkdir(parents=True, exist_ok=existing_evidence)
        if self.work.is_symlink() or (self.work.exists() and not self.work.is_dir()):
            raise release.VerificationError(f"Cannot preserve work at unsafe path: {self.work}")
        self.work.mkdir(parents=True, exist_ok=True)
        self.gates = {
            name: {"status": "not_run", "exitCode": None, "failureKind": None}
            for name in self.gate_names
        }
        self.suite_records = {}
        self.first_failure = {
            "gate": "runner_initialization",
            "exitCode": 2,
            "failureKind": "runner_error",
            "message": reason,
        }
        self.source_database_snapshot = None
        self.initial_lock_sha = ""
        self.initial_workspace_lock = None
        self.manifest = {
            "schemaVersion": 1,
            "task": TASK_NAME,
            "startedAt": release.utc_now(),
            "repository": "danielbyon/PikaDex",
            "repositoryRoot": str(release.REPOSITORY_ROOT),
            "workflowIdentity": self._workflow_identity(),
            "requiredSuites": sorted(self.configuration["requiredSuites"]),
            "artifactRoot": "evidence/",
            "initializationState": "failed",
        }
        self.provenance = {"packageLock": {}}
        logs = self.evidence / "logs"
        logs.mkdir()
        for name in self.gate_names:
            (logs / f"{name}.log").touch(exist_ok=True)
            (logs / f"{name}.exit").write_text("not_run\n", encoding="utf-8")
        self._write_manifest()
        self._save_stage_state()

    def _has_only_current_run_diagnostics(self) -> bool:
        diagnostics = self.evidence / "hosted-simulator-diagnostics"
        try:
            entries = list(self.evidence.iterdir())
            evidence_information = self.evidence.lstat()
            diagnostics_information = diagnostics.lstat()
        except OSError:
            return False
        if (
            not stat.S_ISDIR(evidence_information.st_mode)
            or evidence_information.st_uid != os.getuid()
            or evidence_information.st_mode & 0o022
            or len(entries) != 1
            or entries[0] != diagnostics
            or not stat.S_ISDIR(diagnostics_information.st_mode)
            or diagnostics_information.st_uid != os.getuid()
            or diagnostics_information.st_mode & 0o022
        ):
            return False

        for directory, child_directories, filenames in os.walk(diagnostics, followlinks=False):
            for name in [*child_directories, *filenames]:
                path = Path(directory) / name
                try:
                    information = path.lstat()
                except OSError:
                    return False
                if (
                    stat.S_ISLNK(information.st_mode)
                    or information.st_uid != os.getuid()
                    or information.st_mode & 0o022
                    or not (stat.S_ISDIR(information.st_mode) or stat.S_ISREG(information.st_mode))
                ):
                    return False

        status_path = diagnostics / "collection-status.txt"
        try:
            status = status_path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            return False
        observed = {}
        for line in status.splitlines():
            key, separator, value = line.partition("=")
            if separator:
                observed[key] = value
        workflow = self._workflow_identity()
        return (
            bool(workflow.get("runId"))
            and bool(workflow.get("runAttempt"))
            and observed.get("workflow_run_id") == workflow["runId"]
            and observed.get("workflow_run_attempt") == workflow["runAttempt"]
        )

    def _restore_from_existing_evidence(self) -> None:
        self._validate_root()
        if not self.evidence.is_dir() or self.evidence.is_symlink():
            self._initialize_failure_evidence("The staged verifier did not initialize evidence")
            return
        for path in (self.evidence / "manifest.json", self.evidence / "provenance.json"):
            if path.is_symlink():
                raise release.VerificationError(f"Cannot recover evidence through a symbolic link: {path}")
        try:
            self.manifest = json.loads((self.evidence / "manifest.json").read_text(encoding="utf-8"))
            self.provenance = json.loads((self.evidence / "provenance.json").read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise release.VerificationError(f"Could not recover staged evidence state: {error}") from error
        if not isinstance(self.manifest, dict) or not isinstance(self.provenance, dict):
            raise release.VerificationError("Staged evidence manifest or provenance has an invalid structure")
        if self.manifest.get("workflowIdentity") != self._workflow_identity():
            raise release.VerificationError("Staged evidence belongs to another workflow run or attempt")
        self.gates = self.manifest.get("gates", {})
        if not isinstance(self.gates, dict):
            raise release.VerificationError("Staged manifest has invalid gate records")
        for name in self.gate_names:
            self.gates.setdefault(name, {"status": "not_run", "exitCode": None, "failureKind": None})
        logs = self.evidence / "logs"
        if logs.is_symlink() or (logs.exists() and not logs.is_dir()):
            raise release.VerificationError(f"Cannot recover logs through an unsafe path: {logs}")
        logs.mkdir(parents=True, exist_ok=True)
        for name in self.gate_names:
            log = self.evidence / "logs" / f"{name}.log"
            exit_path = self.evidence / "logs" / f"{name}.exit"
            if log.is_symlink() or exit_path.is_symlink():
                raise release.VerificationError(f"Cannot recover gate evidence through a symbolic link: {name}")
            if not log.exists():
                try:
                    log.touch(exist_ok=False)
                except FileExistsError:
                    pass
            if not exit_path.exists():
                try:
                    with exit_path.open("x", encoding="utf-8") as output:
                        output.write("not_run\n")
                except FileExistsError:
                    pass
        self.suite_records = self.manifest.get("suites", {})
        self.first_failure = self.manifest.get("firstFailure")
        package_lock = self.provenance.get("packageLock", {})
        if not isinstance(package_lock, dict):
            raise release.VerificationError("Staged provenance has invalid package-lock evidence")
        self.provenance["packageLock"] = package_lock
        if "sourceDatabaseBefore" not in self.provenance or "sha256Before" not in package_lock:
            workspace_lock = release.PROJECT_PATH / "project.xcworkspace" / "xcshareddata" / "swiftpm" / "Package.resolved"
            try:
                recovery_source_database = self._snapshot_source_database()
                recovery_package_lock = release.sha256_file(release.PACKAGE_LOCK)
                recovery_workspace_lock = self._lock_snapshot(workspace_lock)
            except Exception as error:
                self.provenance["failureRecoveryBaselineError"] = f"{type(error).__name__}: {error}"
            else:
                self.provenance.setdefault("sourceDatabaseBefore", recovery_source_database)
                package_lock.setdefault("sha256Before", recovery_package_lock)
                package_lock.setdefault("workspaceLockBefore", recovery_workspace_lock)
                self.provenance["failureRecoveryBaseline"] = {
                    "capturedAt": release.utc_now(),
                    "context": "Captured after stage state recovery found incomplete initialization evidence",
                    "sourceDatabase": recovery_source_database,
                    "canonicalPackageLockSha256": recovery_package_lock,
                    "workspacePackageLock": recovery_workspace_lock,
                }
                release.atomic_json(self.evidence / "provenance.json", self.provenance)
        self.source_database_snapshot = self.provenance.get("sourceDatabaseBefore")
        self.initial_lock_sha = package_lock.get("sha256Before", "")
        self.initial_workspace_lock = package_lock.get("workspaceLockBefore")
        self.simulator_destination = self.manifest.get("configuredSimulatorDestination")
        try:
            toolchain = json.loads((self.evidence / "toolchain.json").read_text(encoding="utf-8"))
            self.simulator_info = toolchain.get("simulator", {})
        except (OSError, UnicodeError, json.JSONDecodeError):
            self.simulator_info = {}
        fingerprint_path = self.evidence / "cache-fingerprint.json"
        if fingerprint_path.is_file() and not fingerprint_path.is_symlink():
            self.cache_fingerprint = json.loads(fingerprint_path.read_text(encoding="utf-8"))
        decision_path = self.evidence / "cache-decision.json"
        if decision_path.is_file() and not decision_path.is_symlink():
            self.cache_decision = json.loads(decision_path.read_text(encoding="utf-8"))
        restore_path = self.evidence / "cache-restore-observation.json"
        if restore_path.is_file() and not restore_path.is_symlink():
            self.cache_restore = json.loads(restore_path.read_text(encoding="utf-8"))
        handoff_path = self.evidence / "stage-handoff.json"
        if handoff_path.is_file() and not handoff_path.is_symlink():
            self.stage_handoff = json.loads(handoff_path.read_text(encoding="utf-8"))
        if self.first_failure is None:
            self.first_failure = {
                "gate": "stage_state_recovery",
                "exitCode": 2,
                "failureKind": "incomplete",
                "message": "Stage state was missing; finalization recovered from the retained manifest and provenance",
            }
        self._write_manifest()
        self._save_stage_state()

    def _prepare(self) -> int:
        try:
            self._initialize()
            self.manifest["task"] = TASK_NAME
            self.manifest["cacheVerification"] = {"stage": "prepare", "schemaVersion": STAGE_STATE_SCHEMA_VERSION}
            self.manifest["workflowIdentity"] = self._workflow_identity()
            self._write_manifest()
            for name, action in (
                ("preflight", self._preflight),
                ("toolchain_capture", self._capture_toolchain),
                ("catalog_fingerprint", self._capture_catalog_fingerprint),
            ):
                if not self._gate(name, action):
                    break
                self._save_stage_state()
            self._save_stage_state()
        except Exception as error:
            self._record_stage_error("prepare", error)
        return int(self.first_failure["exitCode"]) if self.first_failure else 0

    def _capture_cache_restore(self, log: Path) -> None:
        expected_key = (self.cache_fingerprint or {}).get("key", "")
        forced = _truthy(os.environ.get("PIKADEX_CACHE_FORCED"))
        self.cache_restore = catalog_cache.classify_cache_restore(
            os.environ.get("PIKADEX_CACHE_RESTORE_OUTCOME", "skipped"),
            os.environ.get("PIKADEX_CACHE_RESTORE_HIT", ""),
            os.environ.get("PIKADEX_CACHE_PRIMARY_KEY", ""),
            os.environ.get("PIKADEX_CACHE_MATCHED_KEY", ""),
            expected_key,
            forced=forced,
        )
        self.cache_decision = {
            "schemaVersion": 1,
            "forcedUncached": forced,
            "restore": self.cache_restore,
            "candidateValidation": {"status": "not_run"},
            "generation": {"status": "not_run"},
            "savePreparation": {"status": "not_run"},
            "saveEligible": False,
        }
        release.atomic_json(self.evidence / "cache-restore-observation.json", self.cache_restore)
        with log.open("a", encoding="utf-8") as output:
            output.write(json.dumps(self.cache_restore, sort_keys=True) + "\n")

    def _catalog_verify(self, log: Path) -> None:
        if self.cache_fingerprint is None:
            raise release.GateFailure("Catalog fingerprint is missing before cache restore", 2, "incomplete")
        self._capture_cache_restore(log)
        restore = self.cache_restore
        exact_key_observed = (
            restore.get("cacheHit") == "true"
            or restore.get("matchedKey") == restore.get("expectedKey")
        )
        if restore.get("accepted"):
            self._validate_exact_cache_candidate(log)
            if self.cache_decision.get("candidateValidation", {}).get("status") == "passed":
                self._write_cache_decision()
                return
            exact_key_observed = True

        cache_usable = bool((self.cache_fingerprint or {}).get("cacheUsable", True))
        can_clear_payload = not exact_key_observed and not restore.get("forced") and cache_usable
        if can_clear_payload:
            try:
                catalog_cache.clear_partial_cache_payload(release.REPOSITORY_ROOT)
            except catalog_cache.CacheStagingUnavailable as error:
                self.cache_decision["savePreparation"] = {
                    "status": "unavailable",
                    "reason": str(error),
                }
        super()._catalog_verify(log)
        self.cache_decision["generation"] = {
            "status": "passed",
            "candidateSha256": self.provenance["candidateDatabase"]["sha256"],
            "candidateBytes": self.provenance["candidateDatabase"]["bytes"],
        }

        if restore.get("forced"):
            self.cache_decision["savePreparation"] = {"status": "bypassed"}
        elif not cache_usable:
            staging = (self.cache_fingerprint or {}).get("cacheStaging", {})
            self.cache_decision["savePreparation"] = {
                "status": "unavailable",
                "reason": staging.get("reason", "Cache staging was not prepared"),
            }
        elif exact_key_observed:
            self.cache_decision["savePreparation"] = {
                "status": "skipped_exact_key_observed",
                "reason": "An exact cache key was reported but its candidate was rejected or inconsistent",
            }
        elif self.cache_decision.get("savePreparation", {}).get("status") != "unavailable":
            try:
                validation = json.loads(
                    (self.pipeline_output / "reports" / "validation.json").read_text(encoding="utf-8")
                )
                crawler = self.provenance.get("crawler", {})
                generation = {
                    "sourceCommit": self.provenance.get("source", {}).get("head"),
                    "pipelineManifestSha256": self.provenance.get("pipelineManifest", {}).get("sha256"),
                    "crawlerRevision": crawler.get("revisionObserved"),
                    "semanticDigest": validation.get("semanticDigest"),
                    "workflowRunId": self._workflow_identity()["runId"],
                    "workflowRunAttempt": self._workflow_identity()["runAttempt"],
                }
                payload = catalog_cache.write_cache_payload(
                    self.candidate,
                    self.cache_payload,
                    self.cache_fingerprint["key"],
                    generation,
                    repository_root=release.REPOSITORY_ROOT,
                    source_root=self.work,
                )
                self.cache_decision["savePreparation"] = {
                    "status": "ready",
                    "candidateSha256": payload["sha256"],
                    "candidateBytes": payload["bytes"],
                }
                self.cache_save_eligible = True
            except Exception as error:
                self.cache_decision["savePreparation"] = {
                    "status": "failed",
                    "reason": f"{type(error).__name__}: {error}",
                }
                self.cache_save_eligible = False
        self.cache_decision["saveEligible"] = self.cache_save_eligible
        self.provenance["catalogCache"] = self.cache_decision
        release.atomic_json(self.evidence / "provenance.json", self.provenance)
        self._write_cache_decision()

    def _validate_exact_cache_candidate(self, log: Path) -> None:
        try:
            candidate = catalog_cache.inspect_cache_payload(
                self.cache_payload,
                self.cache_fingerprint["key"],
            )
        except catalog_cache.CacheCandidateRejected as error:
            self.cache_decision["candidateValidation"] = {
                "status": "rejected_payload",
                "reason": str(error),
            }
            return
        except catalog_cache.CacheCandidateInfrastructureError as error:
            raise release.GateFailure(
                f"Could not inspect exact cache candidate: {error}",
                2,
                "infrastructure_unavailable",
            ) from error

        environment = os.environ.copy()
        environment.update(
            {
                "PIKADEX_PIPELINE_BUILD_ROOT": str(self.work),
                "PIKADEX_CRAWLERS_ROOT": str(self.crawler_root),
            }
        )
        code = self._run_process(
            [
                str(release.PIPELINE_RUNNER),
                "validate-cached",
                "--database",
                str(candidate["candidate"]),
                "--output-dir",
                str(self.pipeline_output),
                "--repository-root",
                str(release.REPOSITORY_ROOT),
                "--crawlers-root",
                str(self.crawler_root),
            ],
            log,
            environment,
        )
        if code == 6:
            self.cache_decision["candidateValidation"] = {
                "status": "rejected_current_validation",
                "validatorExitCode": code,
                "candidateSha256": candidate["sha256"],
                "candidateBytes": candidate["bytes"],
            }
            return
        if code == 2:
            preflight_path = self.pipeline_output / "reports" / "preflight.json"
            try:
                preflight = (
                    json.loads(preflight_path.read_text(encoding="utf-8"))
                    if preflight_path.is_file() and not preflight_path.is_symlink()
                    else None
                )
            except (OSError, UnicodeError, json.JSONDecodeError):
                preflight = None
            if isinstance(preflight, dict) and preflight.get("passed") is False:
                self.cache_decision["candidateValidation"] = {
                    "status": "source_input_drift",
                    "validatorExitCode": code,
                    "preflightReport": "reports/pipeline/preflight.json",
                }
                raise release.GateFailure(
                    "Current reviewed-input preflight rejected the cached candidate",
                    code,
                    "input_drift",
                )
        if code:
            self.cache_decision["candidateValidation"] = {
                "status": "infrastructure_failure",
                "validatorExitCode": code,
            }
            raise release.GateFailure(
                f"Cached-candidate validation failed with infrastructure status {code}",
                code,
                "infrastructure_unavailable",
            )

        validation = self.pipeline_output / "reports" / "cache-candidate-validation.json"
        if not validation.is_file() or validation.is_symlink():
            raise release.GateFailure("Cached-candidate validation evidence is missing", 2, "incomplete")
        candidate_path = self.pipeline_output / "candidate" / "Pokedex.sqlite"
        try:
            imported = catalog_cache.copy_cached_candidate(
                candidate["candidate"],
                candidate_path,
                candidate["sha256"],
                candidate["bytes"],
                repository_root=release.REPOSITORY_ROOT,
                destination_root=self.work,
            )
        except catalog_cache.CacheCandidateRejected as error:
            self.cache_decision["candidateValidation"] = {
                "status": "rejected_during_import",
                "reason": str(error),
            }
            return
        except (catalog_cache.CacheCandidateInfrastructureError, OSError) as error:
            raise release.GateFailure(
                f"Could not safely import validated cache candidate: {error}",
                2,
                "infrastructure_unavailable",
            ) from error

        reports = self._collect_pipeline_reports()
        required_reports = {
            "preflight.json",
            "preflight.txt",
            "validation.json",
            "validation.txt",
            "cache-candidate-validation.json",
        }
        observed_reports = {Path(report).name for report in reports}
        if required_reports - observed_reports:
            raise release.GateFailure(
                f"Cached-candidate validation did not produce required current reports: {sorted(required_reports - observed_reports)}",
                2,
                "incomplete",
            )
        self.provenance["pipelineReports"] = reports
        self.provenance["candidateDatabase"] = {
            "pathRelativeToWorkRoot": "PipelineOutput/candidate/Pokedex.sqlite",
            "sha256": imported["sha256"],
            "bytes": imported["bytes"],
            "generationMode": "exact cache restore; current validation passed",
            "cacheKey": self.cache_fingerprint["key"],
            "validationReport": "reports/pipeline/cache-candidate-validation.json",
            "cachedGeneration": candidate["generation"],
        }
        self.cache_decision["candidateValidation"] = {
            "status": "passed",
            "candidateSha256": imported["sha256"],
            "candidateBytes": imported["bytes"],
            "currentValidationReport": "reports/pipeline/cache-candidate-validation.json",
            "cachedGeneration": candidate["generation"],
        }
        self.cache_decision["generation"] = {"status": "not_run_exact_cache_hit"}
        self.cache_decision["savePreparation"] = {"status": "not_needed_exact_cache_hit"}
        self.cache_decision["saveEligible"] = False
        self.cache_save_eligible = False
        self.provenance["catalogCache"] = self.cache_decision
        release.atomic_json(self.evidence / "provenance.json", self.provenance)
        with log.open("a", encoding="utf-8") as output:
            output.write(f"accepted exact cache candidate: {imported['sha256']} ({imported['bytes']} bytes)\n")

    def _write_cache_decision(self) -> None:
        self.cache_decision["saveEligible"] = self.cache_save_eligible
        release.atomic_json(self.evidence / "cache-decision.json", self.cache_decision)
        self.provenance["catalogCache"] = self.cache_decision
        release.atomic_json(self.evidence / "provenance.json", self.provenance)

    def _write_stage_handoff(self, log: Path) -> None:
        if self.cache_fingerprint is None:
            raise release.GateFailure("Cannot create stage handoff without a catalog fingerprint", 2, "incomplete")
        candidate_record = self.provenance.get("candidateDatabase", {})
        candidate_path = self.candidate
        if not candidate_path.is_file() or candidate_path.is_symlink():
            raise release.GateFailure("Cannot create stage handoff without a verified candidate", 2, "incomplete")
        workspace_lock = release.PROJECT_PATH / "project.xcworkspace" / "xcshareddata" / "swiftpm" / "Package.resolved"
        lock_after = self._lock_snapshot(workspace_lock)
        canonical_lock_sha = release.sha256_file(release.PACKAGE_LOCK)
        if canonical_lock_sha != self.initial_lock_sha:
            raise release.GateFailure("Canonical package lock changed during catalog preparation", 2, "package_lock_modified")
        if self.gates.get("package_provision", {}).get("status") == "passed":
            expected_workspace_lock = {
                "state": "file",
                "sha256": self.initial_lock_sha,
                "bytes": release.PACKAGE_LOCK.stat().st_size,
            }
            if lock_after != expected_workspace_lock:
                raise release.GateFailure("Workspace package lock does not match pinned tooling preparation", 2, "package_lock_modified")
        source_at_handoff = self._snapshot_source_database()
        if source_at_handoff != self.source_database_snapshot:
            raise release.GateFailure("Checkout database changed during catalog preparation", 2, "source_database_modified")
        handoff = {
            "schemaVersion": STAGE_HANDOFF_SCHEMA_VERSION,
            "task": TASK_NAME,
            "workflow": self._workflow_identity(),
            "repository": self._repository_state(),
            "catalogFingerprint": {
                "key": self.cache_fingerprint["key"],
                "sha256": self.cache_fingerprint["sha256"],
            },
            "candidateDatabase": {
                "sha256": candidate_record.get("sha256"),
                "bytes": candidate_record.get("bytes"),
            },
            "sourceDatabaseBefore": self.source_database_snapshot,
            "sourceDatabaseAtHandoff": source_at_handoff,
            "packageLock": {
                "canonicalSha256Before": self.initial_lock_sha,
                "canonicalSha256AtHandoff": canonical_lock_sha,
                "workspaceLockBefore": self.initial_workspace_lock,
                "workspaceLockAtHandoff": lock_after,
            },
            "simulator": self.simulator_info,
            "simulatorDestination": self.simulator_destination,
            "suiteRecordsSha256": _canonical_sha256(self.suite_records),
            "createdAt": release.utc_now(),
        }
        release.atomic_json(self.evidence / "stage-handoff.json", handoff)
        self.stage_handoff = handoff
        self.manifest["stageHandoff"] = "stage-handoff.json"
        with log.open("a", encoding="utf-8") as output:
            output.write(json.dumps(handoff, sort_keys=True) + "\n")

    def _validate_stage_handoff(self, log: Path) -> None:
        handoff_path = self.evidence / "stage-handoff.json"
        if handoff_path.is_symlink() or not handoff_path.is_file():
            raise release.GateFailure("Catalog stage handoff is missing or unsafe", 2, "incomplete")
        try:
            handoff = json.loads(handoff_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise release.GateFailure(f"Catalog stage handoff is unreadable: {error}", 2, "incomplete") from error
        if (
            handoff.get("schemaVersion") != STAGE_HANDOFF_SCHEMA_VERSION
            or handoff.get("task") != TASK_NAME
            or handoff.get("workflow") != self._workflow_identity()
        ):
            raise release.GateFailure("Catalog stage handoff belongs to another task, run, or attempt", 2, "candidate_binding")
        if self._repository_state() != handoff.get("repository"):
            raise release.GateFailure("Repository source state changed between catalog and app stages", 2, "candidate_binding")
        if self.cache_fingerprint is None or handoff.get("catalogFingerprint") != {
            "key": self.cache_fingerprint["key"],
            "sha256": self.cache_fingerprint["sha256"],
        }:
            raise release.GateFailure("Catalog fingerprint changed between verification stages", 2, "candidate_binding")
        current_fingerprint = catalog_cache.build_catalog_fingerprint(
            release.REPOSITORY_ROOT,
            self._toolchain_fingerprint_fields(),
            environment=os.environ,
        )
        if current_fingerprint["key"] != self.cache_fingerprint["key"]:
            raise release.GateFailure("Catalog input fingerprint changed before app verification", 2, "candidate_binding")
        if self._snapshot_source_database() != handoff.get("sourceDatabaseBefore"):
            raise release.GateFailure("Checkout source database changed between catalog and app stages", 2, "source_database_modified")
        if handoff.get("sourceDatabaseAtHandoff") != handoff.get("sourceDatabaseBefore"):
            raise release.GateFailure("Checkout source database changed during catalog verification", 2, "source_database_modified")
        package_lock = handoff.get("packageLock", {})
        current_canonical_lock = release.sha256_file(release.PACKAGE_LOCK)
        if (
            current_canonical_lock != self.initial_lock_sha
            or current_canonical_lock != package_lock.get("canonicalSha256Before")
            or current_canonical_lock != package_lock.get("canonicalSha256AtHandoff")
            or package_lock.get("workspaceLockBefore") != self.initial_workspace_lock
        ):
            raise release.GateFailure("Canonical package lock changed between verification stages", 2, "package_lock_modified")
        workspace_lock = release.PROJECT_PATH / "project.xcworkspace" / "xcshareddata" / "swiftpm" / "Package.resolved"
        current_workspace_lock = self._lock_snapshot(workspace_lock)
        if current_workspace_lock != package_lock.get("workspaceLockAtHandoff"):
            raise release.GateFailure("Workspace package lock changed between verification stages", 2, "package_lock_modified")
        if self.gates.get("package_provision", {}).get("status") == "passed":
            expected_workspace_lock = {
                "state": "file",
                "sha256": self.initial_lock_sha,
                "bytes": release.PACKAGE_LOCK.stat().st_size,
            }
            if current_workspace_lock != expected_workspace_lock:
                raise release.GateFailure("Workspace package lock no longer matches pinned tooling", 2, "package_lock_modified")
        for item in self.provenance.get("reviewedInputs", {}).get("inputs", []):
            relative = item["path"]
            path = (
                self.crawler_root / relative[len("Crawlers/"):]
                if relative.startswith("Crawlers/")
                else release.REPOSITORY_ROOT / relative
            )
            if not path.is_file() or path.is_symlink() or release.sha256_file(path) != item["sha256"]:
                raise release.GateFailure(f"Reviewed source input changed between stages: {relative}", 2, "input_drift")
        self._resolve_simulator(log)
        if self.simulator_info != handoff.get("simulator") or self.simulator_destination != handoff.get("simulatorDestination"):
            raise release.GateFailure("Simulator identity changed between verification stages", 2, "infrastructure_unavailable")
        if _canonical_sha256(self.suite_records) != handoff.get("suiteRecordsSha256"):
            raise release.GateFailure("Required suite configuration changed between verification stages", 2, "suite_configuration")
        expected_candidate = handoff.get("candidateDatabase", {})
        actual_hash = self._require_validated_candidate_hash()
        if (
            actual_hash != expected_candidate.get("sha256")
            or self.candidate.stat().st_size != expected_candidate.get("bytes")
        ):
            raise release.GateFailure("Candidate database no longer matches the stage handoff", 2, "candidate_binding")
        self.stage_handoff = handoff
        with log.open("a", encoding="utf-8") as output:
            output.write("run, source, inputs, package locks, simulator, suites, fingerprint, and candidate matched the catalog handoff\n")

    def _catalog(self) -> int:
        try:
            self._load_stage_state()
            if self.first_failure:
                return 0
            for name, action in (
                ("crawler_provision", self._provision_crawler),
                ("package_provision", self._package_provision),
                ("network_isolation_probe", self._network_probe),
                ("catalog_verify", self._catalog_verify),
                ("candidate_database_binding", self._verify_candidate_binding),
                ("stage_handoff_write", self._write_stage_handoff),
            ):
                if not self._gate(name, action):
                    break
                self._save_stage_state()
            if self.first_failure is not None:
                self.cache_save_eligible = False
            self._write_cache_decision()
            self._save_stage_state()
            self._write_github_output(
                "cache_save_eligible",
                "true" if self.cache_save_eligible else "false",
            )
        except Exception as error:
            self._record_stage_error("catalog", error)
        return int(self.first_failure["exitCode"]) if self.first_failure else 0

    def _app(self) -> int:
        try:
            self._load_stage_state()
            if self.first_failure:
                return 0
            actions = [("stage_handoff_validation", self._validate_stage_handoff), ("pokedex_build", self._app_build)]
            for suite in self.configuration["suites"]:
                actions.append((f"enumerate_{suite['name']}", lambda log, suite=suite: self._enumerate_suite(suite, log)))
                if suite["platform"] == "macos":
                    actions.append((f"build_for_testing_{suite['name']}", lambda log, suite=suite: self._build_for_testing(suite, log)))
                actions.append((f"execute_{suite['name']}", lambda log, suite=suite: self._execute_suite(suite, log)))
            for name, action in actions:
                if not self._gate(name, action):
                    break
                self._save_stage_state()
            self._save_stage_state()
        except Exception as error:
            self._record_stage_error("app", error)
        return int(self.first_failure["exitCode"]) if self.first_failure else 0

    def _record_cache_action_outcomes(self) -> None:
        expected_key = (self.cache_fingerprint or {}).get("key", "")
        forced = _truthy(os.environ.get("PIKADEX_CACHE_FORCED"))
        restore = self.cache_restore or catalog_cache.classify_cache_restore(
            os.environ.get("PIKADEX_CACHE_RESTORE_OUTCOME", "skipped"),
            os.environ.get("PIKADEX_CACHE_RESTORE_HIT", ""),
            os.environ.get("PIKADEX_CACHE_PRIMARY_KEY", ""),
            os.environ.get("PIKADEX_CACHE_MATCHED_KEY", ""),
            expected_key,
            forced=forced,
        )
        save_outcome = os.environ.get("PIKADEX_CACHE_SAVE_OUTCOME", "skipped")
        save_attempted = _truthy(os.environ.get("PIKADEX_CACHE_SAVE_ATTEMPTED"))
        publication = catalog_cache.classify_cache_publication(
            attempted=save_attempted,
            step_outcome=save_outcome,
            key=expected_key,
            action_log=os.environ.get("PIKADEX_CACHE_SAVE_ACTION_LOG"),
            lookup_key=os.environ.get("PIKADEX_CACHE_LOOKUP_KEY"),
        )
        evidence = {
            "schemaVersion": 1,
            "forcedUncached": forced,
            "restore": restore,
            "save": publication,
            "publicationEvidenceLimit": "A successful native save step does not confirm publication; native action logs are retained in the workflow run.",
        }
        release.atomic_json(self.evidence / "cache-actions.json", evidence)
        self.manifest["cacheActions"] = "cache-actions.json"
        self.provenance["cacheActions"] = evidence
        release.atomic_json(self.evidence / "provenance.json", self.provenance)

    def _write_github_output(self, name: str, value: str) -> None:
        output_path = os.environ.get("GITHUB_OUTPUT")
        if output_path:
            with Path(output_path).open("a", encoding="utf-8") as output:
                output.write(f"{name}={value}\n")

    def _finalize(self) -> int:
        try:
            self._load_stage_state()
        except Exception as error:
            try:
                self._restore_from_existing_evidence()
            except Exception as recovery_error:
                try:
                    self._initialize_failure_evidence(
                        f"Could not load stage state ({error}); could not recover evidence ({recovery_error})"
                    )
                except Exception as initialization_error:
                    print(f"Could not initialize final evidence: {initialization_error}", file=sys.stderr)
                    return 2
        workflow_steps = (
            "PIKADEX_VERIFICATION_ROOT_STEP_OUTCOME",
            "PIKADEX_XCODE_STEP_OUTCOME",
            "PIKADEX_PYTHON_TEST_STEP_OUTCOME",
            "PIKADEX_PREPARE_STEP_OUTCOME",
            "PIKADEX_CATALOG_STEP_OUTCOME",
            "PIKADEX_APP_STEP_OUTCOME",
        )
        workflow_outcomes = {name: os.environ.get(name, "unknown") for name in workflow_steps}
        previous_failures = [name for name, outcome in workflow_outcomes.items() if outcome != "success"]
        self.manifest["workflowStepOutcomes"] = {
            name: outcome for name, outcome in workflow_outcomes.items()
        }
        if self.first_failure is None and previous_failures:
            self.first_failure = {
                "gate": previous_failures[0].removeprefix("PIKADEX_").removesuffix("_STEP_OUTCOME").lower(),
                "exitCode": 1,
                "failureKind": "pre_verification_failure",
                "message": "Workflow step(s) did not succeed: "
                + ", ".join(f"{name}={workflow_outcomes[name]}" for name in previous_failures),
            }
        try:
            self._record_cache_action_outcomes()
        except Exception as error:
            if self.first_failure is None:
                self.first_failure = {
                    "gate": "cache_action_evidence",
                    "exitCode": 2,
                    "failureKind": "runner_error",
                    "message": f"Could not record cache action outcomes: {error}",
                }
        for name, action in (
            ("source_database_integrity", self._source_database_integrity),
            ("evidence_completeness", self._evidence_completeness),
        ):
            self._gate(name, action)
            self._save_stage_state()
        self._release_failure_reserve()
        self.manifest["finishedAt"] = release.utc_now()
        self.manifest["runState"] = "failed" if self.first_failure else "passed"
        self.manifest["firstFailure"] = self.first_failure
        self._write_manifest()
        self._save_stage_state()
        print(f"Verification {'failed' if self.first_failure else 'passed'}; evidence: {self.evidence}", flush=True)
        return int(self.first_failure["exitCode"]) if self.first_failure else 0

    def run_stage(self, stage: str) -> int:
        if stage == "prepare":
            return self._prepare()
        if stage == "catalog":
            return self._catalog()
        if stage == "app":
            return self._app()
        if stage == "finalize":
            return self._finalize()
        raise release.VerificationError(f"Unknown CI verification stage: {stage}")


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: ci_catalog_verification.py <prepare|catalog|app|finalize>", file=sys.stderr)
        return 2
    runner = CICatalogVerificationRunner()
    try:
        return runner.run_stage(sys.argv[1])
    except Exception as error:
        print(f"CI catalog verification stage failed: {type(error).__name__}: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
