"""Run the cache-aware CI stages while preserving release-verification evidence."""
from __future__ import annotations

import hashlib
import json
import errno
import math
import os
from datetime import datetime
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import time

if __package__:
    from . import catalog_cache
    from . import release_verification as release
else:
    import catalog_cache
    import release_verification as release


STAGE_STATE_SCHEMA_VERSION = 2
STAGE_HANDOFF_SCHEMA_VERSION = 5
VERIFICATION_PURPOSE = "CI catalog verification"
CATALOG_PREREQUISITE_GATES = (
    "preflight",
    "toolchain_capture",
    "catalog_fingerprint",
    "crawler_provision",
    "package_provision",
    "network_isolation_probe",
    "catalog_verify",
    "candidate_database_binding",
)
CACHED_CANDIDATE_REPORT_NAMES = (
    "preflight.json",
    "preflight.txt",
    "validation.json",
    "validation.txt",
    "cache-candidate-validation.json",
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical_sha256(value: object) -> str:
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return _sha256_bytes(data)


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes"}


class CICatalogVerificationRunner(release.VerificationRunner):
    """Carry one task-bound CI run through fingerprint, catalog, and app stages."""

    task_name = VERIFICATION_PURPOSE

    def __init__(self) -> None:
        super().__init__()
        if os.environ.get("GITHUB_ACTIONS") == "true":
            self.macro_validation_flags = ("-skipMacroValidation",)
        self.stage_state_path = self.evidence / "stage-state.json"
        self.cache_fingerprint: dict | None = None
        self.cache_restore: dict = {}
        self.cache_decision: dict = {}
        self.cache_save_eligible = False
        self.stage_handoff: dict | None = None
        self._cache_pair_output: Path | None = None
        self._cached_pair_descriptor_sha256: str | None = None

    def _planned_gate_names(self) -> list[str]:
        return super()._planned_gate_names() + [
            "catalog_fingerprint",
            "stage_handoff_write",
            "stage_handoff_validation",
        ]

    @property
    def cache_payload(self) -> Path:
        return release.REPOSITORY_ROOT / catalog_cache.CACHE_PAYLOAD_RELATIVE_PATH

    @property
    def cache_candidate_output(self) -> Path:
        return self.work / "CacheCandidateValidation"

    @property
    def reference_output(self) -> Path:
        if self._cache_pair_output is not None:
            return self._cache_pair_output
        if self.cache_decision.get("generation", {}).get("status") == "not_run_exact_cache_hit":
            return self.candidate.parent
        return super().reference_output

    def _workflow_identity(self) -> dict:
        return {
            "runId": os.environ.get("GITHUB_RUN_ID") or None,
            "runAttempt": os.environ.get("GITHUB_RUN_ATTEMPT") or None,
            "workflowRef": os.environ.get("GITHUB_WORKFLOW_REF") or None,
            "workflowSha": os.environ.get("GITHUB_WORKFLOW_SHA") or None,
        }

    @staticmethod
    def _workflow_identity_is_complete(identity: object) -> bool:
        """Require a run, attempt, workflow ref, and full workflow-file SHA."""
        if not isinstance(identity, dict):
            return False
        run_id = identity.get("runId")
        run_attempt = identity.get("runAttempt")
        workflow_ref = identity.get("workflowRef")
        workflow_sha = identity.get("workflowSha")
        return (
            isinstance(run_id, str)
            and run_id.isdecimal()
            and int(run_id) > 0
            and isinstance(run_attempt, str)
            and run_attempt.isdecimal()
            and int(run_attempt) > 0
            and isinstance(workflow_ref, str)
            and bool(workflow_ref.strip())
            and isinstance(workflow_sha, str)
            and len(workflow_sha) == 40
            and all(character in "0123456789abcdef" for character in workflow_sha)
        )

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

    def _toolchain_fingerprint_fields(self, values: dict | None = None) -> dict[str, str]:
        try:
            if values is None:
                values = json.loads((self.evidence / "toolchain.json").read_text(encoding="utf-8"))
            fields = {
                "xcode": values["xcode"],
                "swift": values["swift"],
                "pythonVersion": values["pythonVersion"],
                "macOSVersion": values["macOS"],
                "macOSBuild": values["macOSBuild"],
                "macOSSDK": values["macOSSDK"],
                "macOSSDKBuild": values["macOSSDKBuild"],
                "architecture": values["architecture"],
            }
        except (OSError, UnicodeError, json.JSONDecodeError, KeyError, TypeError) as error:
            raise release.VerificationError(f"Could not construct catalog fingerprint toolchain identity: {error}") from error
        return fields

    def _observe_stage_two_toolchain(self, log: Path) -> dict[str, str]:
        values = self._observe_toolchain(log)
        path = self.evidence / "toolchain-stage-two.json"
        release.atomic_json(path, values)
        self.manifest["stageTwoToolchain"] = path.name
        self.provenance["stageTwoToolchainPath"] = path.name
        release.atomic_json(self.evidence / "provenance.json", self.provenance)
        self._write_manifest()
        return values

    def _require_candidate_closed(self) -> None:
        try:
            result = subprocess.run(
                ["/usr/sbin/lsof", "-t", str(self.candidate)],
                capture_output=True,
                text=True,
                check=False,
            )
        except OSError as error:
            raise release.GateFailure(
                f"Could not confirm that the candidate database is closed: {error}",
                2,
                "infrastructure_unavailable",
            ) from error
        if result.returncode == 0 and result.stdout.strip():
            owners = ", ".join(line.strip() for line in result.stdout.splitlines() if line.strip())
            raise release.GateFailure(
                f"Candidate database is still open by process id(s): {owners}",
                2,
                "candidate_binding",
            )
        if result.returncode != 1 or result.stdout or result.stderr:
            raise release.GateFailure(
                "Could not confirm that the candidate database is closed",
                2,
                "infrastructure_unavailable",
            )

    def _require_validated_candidate_hash(self) -> str:
        digest = super()._require_validated_candidate_hash()
        record = self.provenance.get("candidateDatabase", {})
        expected_bytes = record.get("bytes")
        if type(expected_bytes) is not int or expected_bytes <= 0:
            raise release.GateFailure("Validated candidate database size is missing or invalid", 2, "incomplete")
        try:
            before = catalog_cache.inspect_candidate_file(self.candidate, digest, expected_bytes)
        except catalog_cache.CacheCandidateRejected as error:
            raise release.GateFailure(str(error), 2, "candidate_binding") from error
        except catalog_cache.CacheCandidateInfrastructureError as error:
            raise release.GateFailure(str(error), 2, "infrastructure_unavailable") from error
        self._require_candidate_closed()
        try:
            after = catalog_cache.inspect_candidate_file(self.candidate, digest, expected_bytes)
        except catalog_cache.CacheCandidateRejected as error:
            raise release.GateFailure(str(error), 2, "candidate_binding") from error
        except catalog_cache.CacheCandidateInfrastructureError as error:
            raise release.GateFailure(str(error), 2, "infrastructure_unavailable") from error
        if before["fileIdentity"] != after["fileIdentity"]:
            raise release.GateFailure("Candidate database file identity changed during verification", 2, "candidate_binding")
        record["fileIdentity"] = after["fileIdentity"]
        return digest

    def _catalog_prerequisite_gate_snapshot(self) -> dict[str, dict]:
        snapshot = {}
        for name in CATALOG_PREREQUISITE_GATES:
            record = self.gates.get(name)
            if (
                not isinstance(record, dict)
                or record.get("status") != "passed"
                or not isinstance(record.get("startedAt"), str)
                or not record["startedAt"]
                or not isinstance(record.get("finishedAt"), str)
                or not record["finishedAt"]
                or "exitCode" not in record
                or "failureKind" not in record
            ):
                raise release.GateFailure(
                    f"Catalog prerequisite gate record is missing or incomplete: {name}",
                    2,
                    "incomplete",
                )
            if (
                type(record["exitCode"]) is not int
                or record["exitCode"] != 0
                or record.get("failureKind") not in (None, "")
                or record.get("failure") not in (None, "")
            ):
                raise release.GateFailure(
                    f"Catalog prerequisite gate record is inconsistent: {name}",
                    2,
                    "candidate_binding",
                )
            snapshot[name] = dict(record)
        return snapshot

    def _capture_catalog_fingerprint(self, log: Path) -> None:
        fingerprint = catalog_cache.build_catalog_fingerprint(
            release.REPOSITORY_ROOT,
            self._toolchain_fingerprint_fields(),
            artifact_format="pair",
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
            "task": VERIFICATION_PURPOSE,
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
            "uiSimulatorDestination": self.ui_simulator_destination,
            "uiSimulatorInfo": self.ui_simulator_info,
            "uiSimulatorOwnerToken": self.ui_simulator_owner_token,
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
            or state.get("task") != VERIFICATION_PURPOSE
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
        state_failure = state.get("firstFailure")
        manifest_failure = current_manifest.get("firstFailure")
        for failure_record in (state_failure, manifest_failure):
            if failure_record is not None and (
                not isinstance(failure_record, dict)
                or not isinstance(failure_record.get("gate"), str)
            ):
                raise release.VerificationError("Catalog verification stage state has an invalid first failure")
        self.first_failure = state_failure if state_failure is not None else manifest_failure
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
        ui_destination = state.get("uiSimulatorDestination", "")
        ui_info = state.get("uiSimulatorInfo", {})
        self.ui_simulator_owner_token = state.get("uiSimulatorOwnerToken")
        if (
            not isinstance(ui_destination, str)
            or not isinstance(ui_info, dict)
            or (self.ui_simulator_owner_token is not None and not isinstance(self.ui_simulator_owner_token, str))
        ):
            raise release.VerificationError("Catalog verification stage state has invalid disposable simulator fields")
        self.ui_simulator_destination = ui_destination
        self.ui_simulator_info = ui_info
        if self.ui_simulator_owner_token is None:
            ownership = self.manifest.get("uiSimulatorOwnership")
            if isinstance(ownership, dict):
                self.ui_simulator_owner_token = ownership.get("ownerToken")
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
            "task": VERIFICATION_PURPOSE,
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
            self._workflow_identity_is_complete(workflow)
            and observed.get("workflow_run_id") == workflow["runId"]
            and observed.get("workflow_run_attempt") == workflow["runAttempt"]
            and observed.get("workflow_file_sha") == workflow["workflowSha"]
            and observed.get("workflow_ref") == workflow["workflowRef"]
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
        ownership = self.manifest.get("uiSimulatorOwnership")
        if isinstance(ownership, dict):
            self.ui_simulator_owner_token = ownership.get("ownerToken")
        if self.first_failure is not None and (
            not isinstance(self.first_failure, dict)
            or not isinstance(self.first_failure.get("gate"), str)
        ):
            raise release.VerificationError("Staged manifest has an invalid first failure record")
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
            self.manifest["task"] = VERIFICATION_PURPOSE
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
        self._select_legacy_catalog(log)
        try:
            self._verify_pokemon_reference(log)
        except Exception:
            self.cache_save_eligible = False
            self.cache_decision["saveEligible"] = False
            self.cache_decision["pokemonReference"] = {"status": "failed"}
            self._write_cache_decision()
            raise
        self.cache_decision["pokemonReference"] = {"status": "passed"}
        if self.cache_decision.get("generation", {}).get("status") != "not_run_exact_cache_hit":
            self._prepare_cache_save()
        self.cache_decision["saveEligible"] = self.cache_save_eligible
        self.provenance["catalogCache"] = self.cache_decision
        release.atomic_json(self.evidence / "provenance.json", self.provenance)
        self._write_cache_decision()

    def _verify_pokemon_reference(self, log: Path) -> None:
        if self.cache_decision.get("generation", {}).get("status") != "not_run_exact_cache_hit":
            super()._verify_pokemon_reference(log)
            return
        cached_pair = self._cache_pair_output
        if cached_pair is None or self._cached_pair_descriptor_sha256 is None:
            raise release.GateFailure("Validated cache pair is unavailable for fresh semantic verification", 2, "candidate_binding")
        native_database = cached_pair / "PokemonReference.sqlite"
        self._cache_pair_output = super().reference_output
        super()._verify_pokemon_reference(log, native_database=native_database)
        verified_pair = self.provenance.get("pokemonReference", {}).get("artifacts", {}).get("pair", {})
        if verified_pair.get("descriptorSha256") != self._cached_pair_descriptor_sha256:
            raise release.GateFailure("Freshly verified cache pair differs from the accepted descriptor", 2, "candidate_binding")
        with log.open("a", encoding="utf-8") as output:
            output.write("freshly verified exact cached native catalog pair against the frozen offline baselines\n")

    def _select_legacy_catalog(self, log: Path) -> None:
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
        super()._select_legacy_catalog(log)
        self.cache_decision["generation"] = {
            "status": "passed",
            "candidateSha256": self.provenance["candidateDatabase"]["sha256"],
            "candidateBytes": self.provenance["candidateDatabase"]["bytes"],
        }

    def _prepare_cache_save(self) -> None:
        restore = self.cache_restore
        cache_usable = self.cache_fingerprint.get("cacheUsable", True)
        exact_key_observed = (
            restore.get("accepted") or restore.get("cacheHit") == "true"
            or restore.get("matchedKey") == restore.get("expectedKey")
        )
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
                    expected_sha256=self.provenance["candidateDatabase"]["sha256"],
                    expected_bytes=self.provenance["candidateDatabase"]["bytes"],
            artifact_format="pair",
            native_candidate_path=self.reference_output / "PokemonReference.sqlite",
            pair_descriptor_path=self.reference_output / "CatalogPair.json",
            pair_validation_path=self.reference_output / "pair-validation.json",
            verification_report_path=self.reference_output / "verification.json",
            native_source_root=self.reference_output,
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
                if isinstance(error, catalog_cache.CacheCandidateRejected):
                    self._require_validated_candidate_hash()

    def _retain_rejected_candidate_reports(self, reason: str) -> str:
        evidence_reports = self.evidence / "reports"
        if evidence_reports.is_symlink() or (evidence_reports.exists() and not evidence_reports.is_dir()):
            raise release.VerificationError("Pipeline report evidence path is unsafe")
        evidence_reports.mkdir(parents=True, exist_ok=True)
        destination_root = evidence_reports / "rejected-cache-candidate"
        if destination_root.is_symlink() or (destination_root.exists() and not destination_root.is_dir()):
            raise release.VerificationError("Rejected-candidate evidence path is unsafe")
        destination_root.mkdir(exist_ok=True)

        source_root = self.cache_candidate_output / "reports"
        source_root_status = "ready"
        source_root_error = None
        try:
            output_information = self.cache_candidate_output.lstat()
        except FileNotFoundError:
            source_root_status = "missing"
        except OSError as error:
            source_root_status = "unreadable"
            source_root_error = str(error)
        else:
            if (
                not stat.S_ISDIR(output_information.st_mode)
                or output_information.st_uid != os.getuid()
            ):
                source_root_status = "unsafe"

        if source_root_status == "ready":
            try:
                reports_information = source_root.lstat()
            except FileNotFoundError:
                source_root_status = "missing"
            except OSError as error:
                source_root_status = "unreadable"
                source_root_error = str(error)
            else:
                if (
                    not stat.S_ISDIR(reports_information.st_mode)
                    or reports_information.st_uid != os.getuid()
                ):
                    source_root_status = "unsafe"

        report_records = {}
        for name in CACHED_CANDIDATE_REPORT_NAMES:
            source = source_root / name
            destination = destination_root / name
            if source_root_status != "ready":
                report_records[name] = {"status": source_root_status}
                if source_root_error is not None:
                    report_records[name]["reason"] = source_root_error
                continue
            try:
                information = source.lstat()
            except FileNotFoundError:
                report_records[name] = {"status": "missing"}
                continue
            except OSError as error:
                report_records[name] = {"status": "unreadable", "reason": str(error)}
                continue
            if not stat.S_ISREG(information.st_mode) or information.st_uid != os.getuid():
                report_records[name] = {"status": "unsafe"}
                continue
            try:
                digest = release.sha256_file(source)
                if destination.exists() or destination.is_symlink():
                    if (
                        destination.is_symlink()
                        or not destination.is_file()
                        or release.sha256_file(destination) != digest
                        or destination.stat().st_size != information.st_size
                    ):
                        report_records[name] = {"status": "conflict"}
                        continue
                else:
                    shutil.copy2(source, destination)
                report_records[name] = {
                    "status": "captured",
                    "sha256": digest,
                    "bytes": information.st_size,
                }
            except OSError as error:
                report_records[name] = {"status": "copy_failed", "reason": str(error)}

        capture = {
            "purpose": "reports retained from a rejected cache candidate",
            "reason": reason,
            "status": "complete" if all(item["status"] == "captured" for item in report_records.values()) else "partial",
            "reports": report_records,
        }
        capture_path = destination_root / "capture.json"
        if capture_path.exists() or capture_path.is_symlink():
            if capture_path.is_symlink() or not capture_path.is_file():
                raise release.VerificationError("Refusing to overwrite conflicting rejected-candidate capture evidence")
            try:
                previous_capture = json.loads(capture_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError) as error:
                raise release.VerificationError("Refusing to overwrite unreadable rejected-candidate capture evidence") from error
            if previous_capture != capture:
                raise release.VerificationError("Refusing to overwrite conflicting rejected-candidate capture evidence")
        else:
            release.atomic_json(capture_path, capture)

        relative_capture = capture_path.relative_to(self.evidence).as_posix()
        candidate_validation = self.cache_decision.setdefault("candidateValidation", {})
        candidate_validation["reportCapture"] = relative_capture
        self.manifest["rejectedCacheCandidateEvidence"] = relative_capture
        self.provenance["rejectedCacheCandidateEvidence"] = {
            "path": relative_capture,
            "status": capture["status"],
        }
        release.atomic_json(self.evidence / "provenance.json", self.provenance)
        self._write_manifest()
        return relative_capture

    def _collect_cache_candidate_reports(self) -> list[str]:
        source_root = self.cache_candidate_output / "reports"
        destination_root = self.evidence / "reports" / "pipeline"
        if destination_root.is_symlink() or (destination_root.exists() and not destination_root.is_dir()):
            raise release.GateFailure("Current pipeline report destination is unsafe", 2, "incomplete")
        destination_root.mkdir(parents=True, exist_ok=True)
        collected = []
        for name in CACHED_CANDIDATE_REPORT_NAMES:
            source = source_root / name
            destination = destination_root / name
            if source.is_symlink() or not source.is_file():
                continue
            digest = release.sha256_file(source)
            if destination.exists() or destination.is_symlink():
                if (
                    destination.is_symlink()
                    or not destination.is_file()
                    or release.sha256_file(destination) != digest
                ):
                    raise release.GateFailure(
                        f"Current pipeline report conflicts with retained evidence: {name}",
                        2,
                        "incomplete",
                    )
            else:
                shutil.copy2(source, destination)
            collected.append(destination.relative_to(self.evidence).as_posix())
        return collected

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
            self._retain_rejected_candidate_reports(str(error))
            return
        except catalog_cache.CacheCandidateInfrastructureError as error:
            self._retain_rejected_candidate_reports(str(error))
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
        if self.cache_candidate_output.is_symlink() or (
            self.cache_candidate_output.exists() and not self.cache_candidate_output.is_dir()
        ):
            self._retain_rejected_candidate_reports("Cached-candidate output directory is unsafe")
            raise release.GateFailure("Cached-candidate output directory is unsafe", 2, "incomplete")
        self.cache_candidate_output.mkdir(parents=True, exist_ok=True)
        code = self._run_process(
            [
                str(release.PIPELINE_RUNNER),
                "validate-cached",
                "--database",
                str(candidate["candidate"]),
                "--output-dir",
                str(self.cache_candidate_output),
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
            self._retain_rejected_candidate_reports("Fresh validation rejected the restored candidate")
            return
        if code == 2:
            preflight_path = self.cache_candidate_output / "reports" / "preflight.json"
            try:
                preflight = (
                    json.loads(preflight_path.read_text(encoding="utf-8"))
                    if preflight_path.is_file() and not preflight_path.is_symlink()
                    else None
                )
            except (OSError, UnicodeError, json.JSONDecodeError):
                preflight = None
            if isinstance(preflight, dict) and preflight.get("passed") is False:
                capture_path = self._retain_rejected_candidate_reports(
                    "Fresh reviewed-input preflight rejected the restored candidate"
                )
                self.cache_decision["candidateValidation"] = {
                    "status": "source_input_drift",
                    "validatorExitCode": code,
                    "preflightReport": capture_path.rsplit("/", 1)[0] + "/preflight.json",
                    "reportCapture": capture_path,
                }
                raise release.GateFailure(
                    "Current reviewed-input preflight rejected the cached candidate",
                    code,
                    "input_drift",
                )
        if code:
            capture_path = self._retain_rejected_candidate_reports(
                f"Cached-candidate validation stopped with status {code}"
            )
            self.cache_decision["candidateValidation"] = {
                "status": "infrastructure_failure",
                "validatorExitCode": code,
                "reportCapture": capture_path,
            }
            raise release.GateFailure(
                f"Cached-candidate validation failed with infrastructure status {code}",
                code,
                "infrastructure_unavailable",
            )

        report_root = self.cache_candidate_output / "reports"
        validation_path = report_root / "validation.json"
        validation_evidence_path = report_root / "cache-candidate-validation.json"
        required_reports = {report_root / name for name in CACHED_CANDIDATE_REPORT_NAMES}
        missing_reports = sorted(path.name for path in required_reports if path.is_symlink() or not path.is_file())
        if missing_reports:
            capture_path = self._retain_rejected_candidate_reports(
                f"Fresh cached-candidate validation is missing reports: {missing_reports}"
            )
            raise release.GateFailure(
                f"Cached-candidate validation did not produce required current reports: {missing_reports}; captured {capture_path}",
                2,
                "incomplete",
            )
        try:
            validation_report = json.loads(validation_path.read_text(encoding="utf-8"))
            validation_evidence = json.loads(validation_evidence_path.read_text(encoding="utf-8"))
            validation_bytes = validation_path.read_bytes()
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            self._retain_rejected_candidate_reports(f"Fresh cached-candidate reports are unreadable: {error}")
            raise release.GateFailure(
                f"Cached-candidate validation reports are unreadable: {error}",
                2,
                "incomplete",
            ) from error

        expected_evidence_keys = {
            "schemaVersion",
            "status",
            "databaseSha256",
            "databaseBytes",
            "semanticDigest",
            "validationReportSha256",
            "validationReportBytes",
        }
        evidence_matches_candidate = (
            isinstance(validation_report, dict)
            and isinstance(validation_evidence, dict)
            and set(validation_evidence) == expected_evidence_keys
            and validation_evidence.get("schemaVersion") == 1
            and validation_evidence.get("status") == "passed"
            and validation_evidence.get("databaseSha256") == candidate["sha256"]
            and validation_evidence.get("databaseBytes") == candidate["bytes"]
            and validation_evidence.get("semanticDigest") == validation_report.get("semanticDigest")
            and validation_evidence.get("validationReportSha256") == _sha256_bytes(validation_bytes)
            and validation_evidence.get("validationReportBytes") == len(validation_bytes)
        )
        try:
            generation = catalog_cache.reconcile_generation_provenance(
                candidate["generation"],
                self.cache_fingerprint,
                validation_report,
            )
        except catalog_cache.CacheCandidateRejected as error:
            self.cache_decision["candidateValidation"] = {
                "status": "rejected_cache_provenance",
                "reason": str(error),
                "candidateSha256": candidate["sha256"],
                "candidateBytes": candidate["bytes"],
            }
            self._retain_rejected_candidate_reports(str(error))
            return
        if not evidence_matches_candidate:
            reason = "Fresh cached-candidate validation evidence does not match its report or database"
            self.cache_decision["candidateValidation"] = {
                "status": "rejected_validation_evidence",
                "reason": reason,
                "candidateSha256": candidate["sha256"],
                "candidateBytes": candidate["bytes"],
            }
            self._retain_rejected_candidate_reports(reason)
            return

        candidate_path = self.pipeline_output / "candidate" / "Pokedex.sqlite"
        try:
            imported = catalog_cache.copy_cached_candidate(
                candidate["candidate"],
                candidate_path,
                candidate["sha256"],
                candidate["bytes"],
                repository_root=release.REPOSITORY_ROOT,
                destination_root=self.work,
                expected_key=self.cache_fingerprint["key"],
                pair_destination_root=candidate_path.parent,
            )
        except catalog_cache.CacheCandidateRejected as error:
            self.cache_decision["candidateValidation"] = {
                "status": "rejected_during_import",
                "reason": str(error),
            }
            self._retain_rejected_candidate_reports(str(error))
            return
        except (catalog_cache.CacheCandidateInfrastructureError, OSError) as error:
            self._retain_rejected_candidate_reports(str(error))
            raise release.GateFailure(
                f"Could not safely import validated cache candidate: {error}",
                2,
                "infrastructure_unavailable",
            ) from error

        self._cache_pair_output = candidate_path.parent
        previous_candidate_record = self.provenance.get("candidateDatabase")
        self.provenance["candidateDatabase"] = {
            "pathRelativeToWorkRoot": "PipelineOutput/candidate/Pokedex.sqlite",
            "sha256": imported["sha256"],
            "bytes": imported["bytes"],
        }
        try:
            pair_artifacts = self._reference_artifacts()
            cached_report = json.loads((self.reference_output / "verification.json").read_bytes())
            self._require_reference_report(cached_report, imported["sha256"], pair_artifacts)
            if imported.get("pairDescriptorSha256") != pair_artifacts["pair"]["descriptorSha256"]:
                raise release.GateFailure("Restored catalog pair descriptor changed during validation", 2, "candidate_binding")
            self._cached_pair_descriptor_sha256 = imported["pairDescriptorSha256"]
        except (AttributeError, OSError, KeyError, TypeError, ValueError, release.GateFailure) as error:
            self._cache_pair_output = None
            if previous_candidate_record is None:
                self.provenance.pop("candidateDatabase", None)
            else:
                self.provenance["candidateDatabase"] = previous_candidate_record
            reason = f"Cached catalog pair semantic receipt rejected: {error}"
            self.cache_decision["candidateValidation"] = {
                "status": "rejected_pair_validation",
                "reason": reason,
                "candidateSha256": imported["sha256"],
                "candidateBytes": imported["bytes"],
            }
            self._retain_rejected_candidate_reports(reason)
            return

        reports = self._collect_cache_candidate_reports()
        required_reports = set(CACHED_CANDIDATE_REPORT_NAMES)
        observed_reports = {Path(report).name for report in reports}
        if required_reports - observed_reports:
            self._retain_rejected_candidate_reports(
                f"Current cached-candidate reports could not be retained: {sorted(required_reports - observed_reports)}"
            )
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
            "cachedGeneration": generation,
        }
        self.cache_decision["candidateValidation"] = {
            "status": "passed",
            "candidateSha256": imported["sha256"],
            "candidateBytes": imported["bytes"],
            "catalogPairGenerationID": pair_artifacts["pair"]["generationID"],
            "catalogPairDescriptorSha256": pair_artifacts["pair"]["descriptorSha256"],
            "currentValidationReport": "reports/pipeline/cache-candidate-validation.json",
            "cachedGeneration": generation,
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
        workflow_identity = self._workflow_identity()
        if not self._workflow_identity_is_complete(workflow_identity):
            raise release.GateFailure(
                "Cannot create stage handoff without a complete workflow definition identity",
                2,
                "incomplete",
            )
        prerequisite_gates = self._catalog_prerequisite_gate_snapshot()
        candidate_record = self.provenance.get("candidateDatabase", {})
        candidate_hash = self._require_validated_candidate_hash()
        if (
            candidate_record.get("sha256") != candidate_hash
            or candidate_record.get("bytes") is None
            or not isinstance(candidate_record.get("fileIdentity"), dict)
        ):
            raise release.GateFailure("Cannot create stage handoff without a verified candidate identity", 2, "incomplete")
        reference = self._bound_reference(candidate_hash)
        pair = reference.get("artifacts", {}).get("pair")
        if not isinstance(pair, dict):
            raise release.GateFailure("Cannot create stage handoff without a validated catalog pair", 2, "incomplete")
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
            "task": VERIFICATION_PURPOSE,
            "workflow": workflow_identity,
            "repository": self._repository_state(),
            "catalogPrerequisiteGates": prerequisite_gates,
            "catalogFingerprint": {
                "key": self.cache_fingerprint["key"],
                "sha256": self.cache_fingerprint["sha256"],
            },
            "candidateDatabase": {
                "sha256": candidate_record.get("sha256"),
                "bytes": candidate_record.get("bytes"),
                "fileIdentity": candidate_record.get("fileIdentity"),
            },
            "sourceDatabaseBefore": self.source_database_snapshot,
            "sourceDatabaseAtHandoff": source_at_handoff,
            "pokemonReference": reference,
            "catalogPair": pair,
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
        if not isinstance(handoff, dict):
            raise release.GateFailure("Catalog stage handoff has an invalid shape", 2, "incomplete")
        workflow_identity = self._workflow_identity()
        if not self._workflow_identity_is_complete(workflow_identity):
            raise release.GateFailure(
                "Workflow definition identity is incomplete at app-stage handoff",
                2,
                "incomplete",
            )
        if (
            handoff.get("schemaVersion") != STAGE_HANDOFF_SCHEMA_VERSION
            or handoff.get("task") != VERIFICATION_PURPOSE
            or handoff.get("workflow") != workflow_identity
        ):
            raise release.GateFailure("Catalog stage handoff belongs to another task, run, or attempt", 2, "candidate_binding")
        prerequisite_gates = self._catalog_prerequisite_gate_snapshot()
        if handoff.get("catalogPrerequisiteGates") != prerequisite_gates:
            raise release.GateFailure("Catalog prerequisite gate evidence changed after handoff", 2, "candidate_binding")
        if self._repository_state() != handoff.get("repository"):
            raise release.GateFailure("Repository source state changed between catalog and app stages", 2, "candidate_binding")
        if self.cache_fingerprint is None or handoff.get("catalogFingerprint") != {
            "key": self.cache_fingerprint["key"],
            "sha256": self.cache_fingerprint["sha256"],
        }:
            raise release.GateFailure("Catalog fingerprint changed between verification stages", 2, "candidate_binding")
        observed_toolchain = self._observe_stage_two_toolchain(log)
        try:
            current_fingerprint = catalog_cache.build_catalog_fingerprint(
                release.REPOSITORY_ROOT,
                self._toolchain_fingerprint_fields(observed_toolchain),
                artifact_format="pair",
                environment=os.environ,
            )
        except catalog_cache.FingerprintInputError as error:
            raise release.GateFailure(
                f"Could not verify current catalog fingerprint inputs: {error}",
                2,
                "infrastructure_unavailable",
            ) from error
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
        expected_file_identity = expected_candidate.get("fileIdentity") if isinstance(expected_candidate, dict) else None
        if (
            not isinstance(expected_file_identity, dict)
            or set(expected_file_identity) != {"device", "inode"}
            or type(expected_file_identity.get("device")) is not int
            or type(expected_file_identity.get("inode")) is not int
        ):
            raise release.GateFailure("Candidate file identity is missing or malformed in the stage handoff", 2, "incomplete")
        actual_hash = self._require_validated_candidate_hash()
        current_candidate = self.provenance.get("candidateDatabase", {})
        if (
            actual_hash != expected_candidate.get("sha256")
            or current_candidate.get("bytes") != expected_candidate.get("bytes")
            or current_candidate.get("fileIdentity") != expected_file_identity
        ):
            raise release.GateFailure("Candidate database no longer matches the stage handoff", 2, "candidate_binding")
        reference = self._bound_reference(actual_hash)
        if handoff.get("pokemonReference") != reference:
            raise release.GateFailure("Pokémon reference artifacts differ from the stage handoff", 2, "candidate_binding")
        if handoff.get("catalogPair") != reference.get("artifacts", {}).get("pair"):
            raise release.GateFailure("Catalog pair identity differs from the stage handoff", 2, "candidate_binding")
        self.stage_handoff = handoff
        with log.open("a", encoding="utf-8") as output:
            output.write("run, source, inputs, package locks, simulator, suites, fingerprint, candidate, and catalog pair matched the handoff\n")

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
            actions.extend(self._suite_plan())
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

    def _publish_terminal_evidence_output(self) -> None:
        """Expose upload eligibility only after matching terminal files are persisted."""
        output_path = os.environ.get("GITHUB_OUTPUT")
        if not output_path:
            return

        identity = self._workflow_identity()
        if not self._workflow_identity_is_complete(identity):
            raise release.VerificationError("Terminal evidence has no complete current workflow identity")
        try:
            persisted_manifest = json.loads(
                (self.evidence / "manifest.json").read_text(encoding="utf-8")
            )
            persisted_state = json.loads(self.stage_state_path.read_text(encoding="utf-8"))
            if not isinstance(persisted_manifest, dict) or not isinstance(persisted_state, dict):
                raise release.VerificationError("Persisted terminal evidence is not a JSON object")
            finished_at = persisted_manifest.get("finishedAt")
            finished = datetime.fromisoformat(finished_at.replace("Z", "+00:00"))
        except (OSError, UnicodeError, json.JSONDecodeError, AttributeError, TypeError, ValueError) as error:
            raise release.VerificationError("Persisted terminal evidence could not be validated") from error

        run_state = persisted_manifest.get("runState") if isinstance(persisted_manifest, dict) else None
        first_failure = persisted_manifest.get("firstFailure")
        if (
            persisted_manifest != self.manifest
            or persisted_manifest.get("task") != VERIFICATION_PURPOSE
            or persisted_manifest.get("workflowIdentity") != identity
            or run_state not in {"passed", "failed"}
            or not isinstance(persisted_manifest.get("gates"), dict)
            or not isinstance(persisted_manifest.get("suites"), dict)
            or (run_state == "passed" and first_failure is not None)
            or (run_state == "failed" and (
                not isinstance(first_failure, dict)
                or not isinstance(first_failure.get("gate"), str)
                or type(first_failure.get("exitCode")) is not int
            ))
            or finished.tzinfo is None
            or finished.utcoffset() is None
            or persisted_state.get("schemaVersion") != STAGE_STATE_SCHEMA_VERSION
            or persisted_state.get("task") != VERIFICATION_PURPOSE
            or persisted_state.get("runnerRoot") != str(self.root)
            or persisted_state.get("workflow") != identity
            or persisted_state.get("manifest") != persisted_manifest
        ):
            raise release.VerificationError("Persisted terminal evidence is stale, incomplete, or mismatched")

        values = (
            ("terminal_run_state", run_state),
            ("terminal_run_id", identity["runId"]),
            ("terminal_run_attempt", identity["runAttempt"]),
            ("terminal_workflow_ref", identity["workflowRef"]),
            ("terminal_workflow_sha", identity["workflowSha"]),
        )
        if any("\n" in value or "\r" in value for _, value in values):
            raise release.VerificationError("Terminal evidence workflow identity is not safe for step output")
        with Path(output_path).open("a", encoding="utf-8") as output:
            output.writelines(f"{name}={value}\n" for name, value in values)

    def _cleanup_disposable_simulator_with_deadline(self, log: Path) -> None:
        """Run the existing exact-owner cleanup only with its full bounded phase available."""
        raw_deadline = os.environ.get("PIKADEX_SIMULATOR_CLEANUP_DEADLINE_MONOTONIC")
        try:
            deadline = float(raw_deadline) if raw_deadline is not None else math.nan
        except ValueError:
            deadline = math.nan
        remaining = deadline - time.monotonic()
        if not math.isfinite(deadline) or remaining < 12 * 60:
            raise release.GateFailure(
                "Simulator cleanup was not admitted with its full 12-minute bounded phase",
                2,
                "simulator_cleanup_not_admitted",
            )
        self._cleanup_disposable_ui_simulator(
            log, deadline_monotonic=deadline
        )
        if time.monotonic() >= deadline:
            raise release.GateFailure(
                "Simulator cleanup completed after its deadline", 2,
                "simulator_cleanup_not_admitted",
            )

    def _validate_simulator_cleanup_receipt(self, log: Path) -> None:
        """Validate the run-bound ownership record without touching CoreSimulator."""
        if not self._requires_disposable_ui_simulator():
            return
        record = self._read_ui_simulator_ownership()
        device_identifier = record.get("deviceIdentifier")
        owner_token = record.get("ownerToken")
        device = record.get("device")
        try:
            canonical_identifier = str(release.uuid.UUID(device_identifier))
            device_identifier = str(release.uuid.UUID(device.get("identifier")))
            release.uuid.UUID(owner_token)
        except (ValueError, TypeError, AttributeError) as error:
            raise release.GateFailure(
                "Early simulator cleanup ownership identity is invalid",
                2,
                "simulator_cleanup_unverified",
            ) from error
        stage_info = self.ui_simulator_info
        if not isinstance(stage_info, dict):
            raise release.GateFailure(
                "Early simulator cleanup stage identity is invalid",
                2,
                "simulator_cleanup_unverified",
            )
        expected = stage_info.get("identifier")
        if expected is not None:
            try:
                expected = str(release.uuid.UUID(expected))
            except (ValueError, TypeError, AttributeError) as error:
                raise release.GateFailure(
                    "Early simulator cleanup stage identity is invalid",
                    2,
                    "simulator_cleanup_unverified",
                ) from error
        destination = self.ui_simulator_destination
        if destination:
            prefix = "platform=iOS Simulator,id="
            if not isinstance(destination, str) or not destination.startswith(prefix):
                raise release.GateFailure(
                    "Early simulator cleanup stage destination is invalid",
                    2,
                    "simulator_cleanup_unverified",
                )
            try:
                destination_identifier = str(release.uuid.UUID(destination[len(prefix):]))
            except (ValueError, TypeError, AttributeError) as error:
                raise release.GateFailure(
                    "Early simulator cleanup stage destination is invalid",
                    2,
                    "simulator_cleanup_unverified",
                ) from error
        else:
            destination_identifier = None
        workflow = self._workflow_identity()
        if (
            record.get("state") != "deleted"
            or canonical_identifier != device_identifier
            or (expected is not None and expected != canonical_identifier)
            or (destination_identifier is not None and destination_identifier != canonical_identifier)
            or not isinstance(self.ui_simulator_owner_token, str)
            or owner_token != self.ui_simulator_owner_token
            or record.get("task") != VERIFICATION_PURPOSE
            or record.get("verificationRoot") != str(self.root)
            or not self._workflow_identity_is_complete(workflow)
            or record.get("workflowIdentity") != workflow
        ):
            raise release.GateFailure(
                "Early simulator cleanup proof is missing, mismatched, or incomplete",
                2,
                "simulator_cleanup_unverified",
            )
        with log.open("a", encoding="utf-8") as output:
            output.write("validated same-run deleted simulator ownership record; no simulator command issued\n")

    @staticmethod
    def _is_protected_evidence_path(path: Path, *, directory: bool = False) -> bool:
        information = path.lstat()
        return (
            information.st_uid == os.getuid()
            and not information.st_mode & 0o022
            and (
                stat.S_ISDIR(information.st_mode) if directory
                else stat.S_ISREG(information.st_mode) and information.st_nlink == 1
            )
        )

    def _inventory_contains_only_completed_enumerations(self, directory: Path) -> bool:
        """Recognize the verifier's evidence written before disposable UI provisioning."""
        try:
            if not self._is_protected_evidence_path(directory, directory=True):
                return False
        except FileNotFoundError:
            return True
        entries = {path.name: path for path in directory.iterdir()}
        if not entries:
            return True

        order = {gate: index for index, (gate, _) in enumerate(self._suite_plan())}
        failure = order.get(self.first_failure["gate"])
        provision = order.get("disposable_simulator_provision")
        if failure is None or provision is None:
            return False
        for suite in self.configuration["suites"]:
            name = suite["name"]
            paths = [entries.pop(f"{name}{suffix}.json", None) for suffix in ("", "-enumeration")]
            if all(path is None for path in paths):
                continue
            gate_name = f"enumerate_{name}"
            gate = self.gates.get(gate_name, {})
            if (
                suite.get("disposableSimulator") is True
                or order.get(gate_name, len(order)) >= min(failure, provision)
                or not isinstance(gate, dict)
                or gate.get("status") != "passed"
                or type(gate.get("exitCode")) is not int or gate["exitCode"] != 0
                or gate.get("failureKind") is not None or gate.get("failure") is not None
                or any(path is None or not self._is_protected_evidence_path(path) for path in paths)
            ):
                return False
            receipt = self.evidence / "logs" / f"{gate_name}.exit"
            if not self._is_protected_evidence_path(receipt) or receipt.read_text(encoding="utf-8") != "0\n":
                return False

            saved = self.suite_records.get(name)
            if not isinstance(saved, dict):
                return False
            # Execution adds results to stage state, not to the enumeration files.
            expected = {
                key: value for key, value in saved.items()
                if key not in {"executionStarted", "resultVerification"}
            }
            if "targets" in expected:
                targets = expected["targets"]
                if not isinstance(targets, list) or any(not isinstance(target, dict) for target in targets):
                    return False
                expected["targets"] = [
                    {key: value for key, value in target.items() if key != "resultVerification"}
                    for target in targets
                ]
            record, raw = (json.loads(path.read_text(encoding="utf-8")) for path in paths)
            reconciliation = expected.get("sourceReconciliation")
            if (
                record != expected
                or expected.get("suite") != name
                or any(expected.get(key) != suite[key] for key in ("scheme", "platform", "targetName", "targetIdentifier"))
                or not isinstance(reconciliation, dict)
                or reconciliation.get("passed") is not True
                or not isinstance(raw, dict)
            ):
                return False
            plans = raw.get("values")
            if (
                not isinstance(plans, list) or len(plans) != 1
                or not isinstance(plans[0], dict)
                or plans[0].get("kind") != "plan" or plans[0].get("name") != suite["scheme"]
            ):
                return False
            cases = release.extract_enumerated_tests(raw, expected.get("targets"))
            if (
                expected.get("compiledExecutableTests") != sorted(cases)
                or type(expected.get("compiledExecutableCount")) is not int
                or expected["compiledExecutableCount"] != len(cases)
            ):
                return False
        return not entries

    def _record_never_provisioned_cleanup(self) -> bool:
        """Record no cleanup requirement only when this run proves provisioning never started."""
        workflow = self._workflow_identity()
        provision = self.gates.get("disposable_simulator_provision")
        cleanup = self.gates.get("disposable_simulator_cleanup")
        persisted_gates = self.manifest.get("gates")
        workflow_outcomes = self.manifest.get("workflowStepOutcomes", {})
        app_outcome = workflow_outcomes.get("PIKADEX_APP_STEP_OUTCOME")
        cleanup_outcome = workflow_outcomes.get("PIKADEX_SIMULATOR_CLEANUP_STEP_OUTCOME")
        logs = self.evidence / "logs"
        provision_log = logs / "disposable_simulator_provision.log"
        provision_exit = logs / "disposable_simulator_provision.exit"
        cleanup_log = logs / "disposable_simulator_cleanup.log"
        cleanup_exit = logs / "disposable_simulator_cleanup.exit"
        owner_path = self.evidence / "inventory" / "ui-simulator-ownership.json"
        existing_disposition = self.manifest.get("simulatorCleanupDisposition")
        expected_disposition = {
            "status": "not_required",
            "reason": "disposable simulator provision gate remained not_run",
            "workflowIdentity": workflow,
        }
        try:
            if (
                not self._is_protected_evidence_path(self.evidence, directory=True)
                or not self._is_protected_evidence_path(logs, directory=True)
            ):
                return False
            provision_log_is_empty = (
                provision_log.is_file() and not provision_log.is_symlink() and provision_log.stat().st_size == 0
            )
            cleanup_log_is_empty = (
                cleanup_log.is_file() and not cleanup_log.is_symlink() and cleanup_log.stat().st_size == 0
            )
            provision_never_started = (
                provision_exit.is_file() and not provision_exit.is_symlink()
                and provision_exit.read_text(encoding="utf-8") == "not_run\n"
            )
            cleanup_never_started = (
                cleanup_exit.is_file() and not cleanup_exit.is_symlink()
                and cleanup_exit.read_text(encoding="utf-8") in {"not_run\n", "not_required\n"}
            )
            cleanup_completed_without_owner = (
                cleanup_exit.is_file() and not cleanup_exit.is_symlink()
                and cleanup_exit.read_text(encoding="utf-8") == "0\n"
            )
        except (OSError, UnicodeError):
            return False
        cleanup_not_run = cleanup == {"status": "not_run", "exitCode": None, "failureKind": None}
        cleanup_passed_without_owner = (
            isinstance(cleanup, dict)
            and cleanup.get("status") == "passed"
            and type(cleanup.get("exitCode")) is int
            and cleanup["exitCode"] == 0
            and cleanup.get("failureKind") is None
            and cleanup.get("failure") is None
            and cleanup.get("simulatorObservation") == {"unavailable": "VerificationError"}
            and set(cleanup).issubset({
                "status", "startedAt", "finishedAt", "exitCode", "failureKind", "simulatorObservation",
            })
        )
        cleanup_outcome_is_unstarted = cleanup_not_run and cleanup_outcome == "skipped" and cleanup_never_started
        cleanup_outcome_is_noop = (
            cleanup_passed_without_owner and cleanup_outcome == "success" and cleanup_completed_without_owner
        )
        if not (
            self._workflow_identity_is_complete(workflow)
            and self.manifest.get("workflowIdentity") == workflow
            and isinstance(self.first_failure, dict)
            and self.first_failure.get("gate") != "disposable_simulator_cleanup"
            and app_outcome in {"failure", "cancelled", "skipped"}
            and isinstance(provision, dict)
            and provision == {"status": "not_run", "exitCode": None, "failureKind": None}
            and isinstance(persisted_gates, dict)
            and persisted_gates.get("disposable_simulator_provision") == provision
            and provision_never_started
            and provision_log_is_empty
            and (cleanup_outcome_is_unstarted or cleanup_outcome_is_noop)
            and persisted_gates.get("disposable_simulator_cleanup") == cleanup
            and cleanup_log_is_empty
            and self.manifest.get("uiSimulatorOwnership") is None
            and self.ui_simulator_info == {}
            and self.ui_simulator_destination == ""
            and self.ui_simulator_owner_token is None
        ):
            return False
        try:
            if (
                not self._inventory_contains_only_completed_enumerations(owner_path.parent)
                or owner_path.is_symlink() or owner_path.exists()
            ):
                return False
        except (OSError, ValueError, KeyError, TypeError, RecursionError, release.VerificationError):
            return False
        if existing_disposition is not None and existing_disposition != expected_disposition:
            return False
        self.manifest["simulatorCleanupDisposition"] = expected_disposition
        return True

    @staticmethod
    def _cleanup_not_admitted(log: Path) -> None:
        raise release.GateFailure(
            "Early simulator cleanup was skipped or failed; finalization will not retry deletion",
            2,
            "simulator_cleanup_not_admitted",
        )

    def _finalize_simulator_cleanup(self) -> None:
        name = "disposable_simulator_cleanup"
        if not self._requires_disposable_ui_simulator():
            return
        record = self.gates.get(name)
        if not isinstance(record, dict):
            record = {"status": "pending"}
            self.gates[name] = record
        status = record.get("status")
        if status in {"not_run", "passed"} and self._record_never_provisioned_cleanup():
            return
        if status == "passed":
            try:
                if os.environ.get("PIKADEX_SIMULATOR_CLEANUP_STEP_OUTCOME") != "success":
                    raise release.GateFailure(
                        "Simulator cleanup step did not complete successfully",
                        2,
                        "simulator_cleanup_unverified",
                    )
                self._validate_simulator_cleanup_receipt(self.evidence / "logs" / f"{name}.log")
            except (release.GateFailure, release.VerificationError, OSError) as error:
                exit_code = error.exit_code if isinstance(error, release.GateFailure) else 2
                failure_kind = (
                    error.failure_kind if isinstance(error, release.GateFailure)
                    else "simulator_cleanup_unverified"
                )
                record.update({
                    "status": "failed",
                    "exitCode": exit_code,
                    "failureKind": failure_kind or "simulator_cleanup_unverified",
                    "failure": str(error),
                })
                if self.first_failure is None:
                    self.first_failure = {
                        "gate": name,
                        "exitCode": exit_code,
                        "failureKind": record["failureKind"],
                        "message": str(error),
                    }
                (self.evidence / "logs" / f"{name}.exit").write_text(
                    f"{exit_code}\n", encoding="utf-8"
                )
            return
        if status == "failed":
            if self.first_failure is None:
                self.first_failure = {
                    "gate": name,
                    "exitCode": int(record.get("exitCode") or 2),
                    "failureKind": record.get("failureKind") or "simulator_cleanup_unverified",
                    "message": record.get("failure") or "Simulator cleanup did not complete",
                }
            return
        self._gate(name, self._cleanup_not_admitted)

    def _finalize(self) -> int:
        # Recovery may create missing evidence, but must not use a displaced logs directory.
        try:
            self._validate_root()
            for directory in (self.evidence, self.evidence / "logs"):
                try:
                    protected = self._is_protected_evidence_path(directory, directory=True)
                except FileNotFoundError:
                    break
                if not protected:
                    raise release.VerificationError(f"Unsafe finalization evidence directory: {directory}")
        except (OSError, release.VerificationError) as error:
            print(f"Refusing to finalize through unsafe evidence: {error}", file=sys.stderr)
            return 2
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
            "PIKADEX_SIMULATOR_CLEANUP_STEP_OUTCOME",
        )
        workflow_outcomes = {name: os.environ.get(name, "unknown") for name in workflow_steps}
        previous_failures = [
            name for name, outcome in workflow_outcomes.items()
            if outcome != "success" and name != "PIKADEX_SIMULATOR_CLEANUP_STEP_OUTCOME"
        ]
        self.manifest["workflowStepOutcomes"] = {
            name: outcome for name, outcome in workflow_outcomes.items()
        }
        if previous_failures and (
            self.first_failure is None
            or self.first_failure.get("gate") == "runner_initialization"
        ):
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
        if "disposable_simulator_cleanup" in self.gates:
            self._finalize_simulator_cleanup()
            self._save_stage_state()
        for name, action in (
            ("source_database_integrity", self._source_database_integrity),
            ("evidence_completeness", self._evidence_completeness),
        ):
            if name in self.gates:
                self._gate(name, action)
                self._save_stage_state()
        self._release_failure_reserve()
        self.manifest["finishedAt"] = release.utc_now()
        self.manifest["runState"] = "failed" if self.first_failure else "passed"
        self.manifest["firstFailure"] = self.first_failure
        self._write_manifest()
        self._save_stage_state()
        self._publish_terminal_evidence_output()
        print(f"Verification {'failed' if self.first_failure else 'passed'}; evidence: {self.evidence}", flush=True)
        return int(self.first_failure["exitCode"]) if self.first_failure else 0

    def run_stage(self, stage: str) -> int:
        if stage == "prepare":
            return self._prepare()
        if stage == "catalog":
            return self._catalog()
        if stage == "app":
            return self._app()
        if stage == "cleanup":
            self._load_stage_state()
            name = "disposable_simulator_cleanup"
            if name not in self.gates:
                if not self._requires_disposable_ui_simulator():
                    print("No disposable simulator cleanup is required for this run", flush=True)
                    return 0
                raise release.VerificationError("No owned simulator cleanup is required for this run")
            self._gate(name, self._cleanup_disposable_simulator_with_deadline)
            self._save_stage_state()
            record = self.gates[name]
            return 0 if record.get("status") == "passed" else int(record.get("exitCode") or 2)
        if stage == "finalize":
            return self._finalize()
        raise release.VerificationError(f"Unknown CI verification stage: {stage}")


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: ci_catalog_verification.py <prepare|catalog|app|cleanup|finalize>", file=sys.stderr)
        return 2
    runner = CICatalogVerificationRunner()
    try:
        return runner.run_stage(sys.argv[1])
    except Exception as error:
        print(f"CI catalog verification stage failed: {type(error).__name__}: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
