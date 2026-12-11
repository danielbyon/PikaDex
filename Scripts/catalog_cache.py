"""Build catalog cache identities and validate the native cache payload."""

from __future__ import annotations

import hashlib
import json
import errno
import os
from pathlib import Path, PurePosixPath
import re
import tempfile
import stat
import subprocess
from typing import Mapping


FINGERPRINT_PREFIX = "pikadex-catalog-v1-"
CACHE_PAYLOAD_RELATIVE_PATH = "build/ci-catalog-cache/payload"
CACHE_PAYLOAD_SCHEMA_VERSION = 1
MAX_CACHE_METADATA_BYTES = 64 * 1024
GENERATION_METADATA_KEYS = {
    "sourceCommit",
    "pipelineManifestSha256",
    "crawlerRevision",
    "semanticDigest",
    "workflowRunId",
    "workflowRunAttempt",
}
CACHE_STAGING_MARKER = ".pokedex-catalog-cache"
CACHE_STAGING_MARKER_CONTENT = "PikaDex catalog cache staging directory.\n"

STATIC_FILES = {
    "Pokedex.xcodeproj/project.pbxproj",
    "Pokedex.xcodeproj/xcshareddata/xcschemes/DatabaseLoader.xcscheme",
    "Pokedex.xcodeproj/xcshareddata/xcschemes/DatabaseValidator.xcscheme",
    "Pokedex.xcodeproj/xcshareddata/xcschemes/DatabasePipeline.xcscheme",
    "Scripts/pokedex-data-pipeline",
    "Scripts/pokedex-release-verification",
    "Scripts/release_verification.py",
    "Scripts/pokemon_reference_verification.py",
    "Scripts/pokemon_reference_projection.py",
    "Scripts/pokemon_reference_native.py",
    "Scripts/move_reference_projection.py",
    "Scripts/ci_catalog_verification.py",
    "Scripts/check-generated-pokedex-database.sh",
    "Scripts/DataPipeline/PokemonReferenceBaseline/projection-manifest.json",
    "Scripts/DataPipeline/MoveReferenceBaseline/projection-manifest.json",
    "Scripts/catalog_cache.py",
    "Scripts/run-with-network-denied",
    "Scripts/DataPipeline/pipeline-manifest.json",
    "Scripts/DataPipeline/crawler-source.json",
    "Scripts/DataPipeline/Package.resolved",
    "Modules/PokedexCore/Persistence/Pokedex.xcdatamodeld/.xccurrentversion",
}
EXECUTABLE_FILES = {
    "Scripts/pokedex-data-pipeline",
    "Scripts/pokedex-release-verification",
    "Scripts/run-with-network-denied",
}
SOURCE_ROOTS = (
    "DatabaseLoader/",
    "DatabaseValidator/",
    "Scripts/DatabasePipeline/",
    "Scripts/DatabasePipelineSupport/",
    "Modules/PokedexCore/",
)
MODEL_ROOT = "Modules/PokedexCore/Persistence/Pokedex.xcdatamodeld/"
TOOLCHAIN_FIELDS = (
    "xcode",
    "swift",
    "pythonVersion",
    "macOSVersion",
    "macOSBuild",
    "macOSSDK",
    "macOSSDKBuild",
    "architecture",
)
BUILD_ENVIRONMENT_ALLOWLIST = (
    "ARCHS",
    "SDKROOT",
    "SWIFT_VERSION",
    "ONLY_ACTIVE_ARCH",
    "MACOSX_DEPLOYMENT_TARGET",
    "IPHONEOS_DEPLOYMENT_TARGET",
)
XCODE_OFFLINE_FLAGS = (
    "-disableAutomaticPackageResolution",
    "-onlyUsePackageVersionsFromResolvedFile",
    "-skipPackageUpdates",
)


class FingerprintInputError(RuntimeError):
    """A required catalog dependency or scalar could not be verified."""


class CacheCandidateRejected(RuntimeError):
    """A restored cache payload does not satisfy the candidate contract."""


class CacheCandidateInfrastructureError(RuntimeError):
    """The candidate could not be inspected because the host failed."""


class CacheStagingUnavailable(RuntimeError):
    """The stable cache path is unsafe or cannot be prepared for restore."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _tracked_file_modes(root: Path) -> dict[str, int]:
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "ls-files", "--stage", "-z"],
            capture_output=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as error:
        raise FingerprintInputError(f"Could not read the tracked file inventory: {error}") from error

    files: dict[str, int] = {}
    for record in result.stdout.split(b"\0"):
        if not record:
            continue
        try:
            metadata, encoded_path = record.split(b"\t", 1)
            mode, _object_id, stage = metadata.decode("ascii").split()
            relative = encoded_path.decode("utf-8")
        except (UnicodeDecodeError, ValueError) as error:
            raise FingerprintInputError("Git returned an invalid tracked file entry") from error
        if stage != "0":
            raise FingerprintInputError(f"Unmerged tracked file cannot be fingerprinted: {relative}")
        files[relative] = int(mode, 8)
    return files


def _untracked_relevant_files(root: Path) -> list[str]:
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "ls-files", "--others", "--exclude-standard", "-z"],
            capture_output=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as error:
        raise FingerprintInputError(f"Could not inspect untracked catalog inputs: {error}") from error
    paths = [os.fsdecode(item) for item in result.stdout.split(b"\0") if item]
    return sorted(path for path in paths if _selected_by_path(path))


def _selected_by_path(relative: str) -> bool:
    if relative in STATIC_FILES:
        return True
    if relative.startswith((MODEL_ROOT, "Scripts/DataPipeline/PokemonReferenceBaseline/",
                            "Scripts/DataPipeline/MoveReferenceBaseline/")):
        return True
    if relative.startswith(SOURCE_ROOTS):
        return relative.endswith(".swift") and not any(
            part in {"Tests", "Documentation.docc"} for part in PurePosixPath(relative).parts
        )
    return False


def _selected_paths(tracked_files: Mapping[str, int]) -> list[str]:
    selected = {relative for relative in tracked_files if _selected_by_path(relative)}
    missing = sorted(STATIC_FILES - selected)
    if missing:
        raise FingerprintInputError(f"Required tracked catalog input is missing: {missing[0]}")
    for root in SOURCE_ROOTS:
        if not any(path.startswith(root) and path.endswith(".swift") for path in selected):
            raise FingerprintInputError(f"Required Swift source inventory is empty: {root}")
    if not any(path.startswith(MODEL_ROOT) and path.endswith("/contents") for path in selected):
        raise FingerprintInputError("The authoritative Pokedex model bundle has no tracked model contents")
    return sorted(selected)


def _mode_string(mode: int) -> str:
    return f"{mode:06o}"


def _read_dependency(root: Path, relative: str, mode: int) -> dict:
    relative_path = PurePosixPath(relative)
    if relative_path.is_absolute() or any(part in {".", ".."} for part in relative_path.parts):
        raise FingerprintInputError(f"Catalog input path is unsafe: {relative}")
    path = root
    try:
        for component in relative_path.parts[:-1]:
            path = path / component
            parent_information = path.lstat()
            if not stat.S_ISDIR(parent_information.st_mode):
                raise FingerprintInputError(f"Catalog input parent is not a real directory: {relative}")
        path = path / relative_path.parts[-1]
        information = path.lstat()
    except FingerprintInputError:
        raise
    except OSError as error:
        raise FingerprintInputError(f"Catalog input is missing or unreadable: {relative}: {error}") from error
    if not stat.S_ISREG(information.st_mode):
        raise FingerprintInputError(f"Catalog input is not a regular file: {relative}")
    if mode not in {0o100644, 0o100755}:
        raise FingerprintInputError(f"Catalog input has an unsupported Git mode: {relative}")
    if relative in EXECUTABLE_FILES and mode != 0o100755:
        raise FingerprintInputError(f"Required generation script is not executable in Git: {relative}")
    return {"path": relative, "sha256": sha256_file(path), "gitMode": _mode_string(mode)}


def _manifest_identities(root: Path) -> tuple[list[dict], list[dict]]:
    manifest_path = root / "Scripts/DataPipeline/pipeline-manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise FingerprintInputError(f"Pipeline manifest is missing or malformed: {error}") from error

    result = []
    for section in ("sourceInputs", "modelInputs"):
        entries = manifest.get(section)
        if not isinstance(entries, list) or not entries:
            raise FingerprintInputError(f"Pipeline manifest must contain a nonempty {section} array")
        observed = set()
        normalized = []
        for entry in entries:
            if not isinstance(entry, dict):
                raise FingerprintInputError(f"Pipeline manifest contains an invalid {section} entry")
            relative = entry.get("path")
            digest = entry.get("sha256")
            if (
                not isinstance(relative, str)
                or not relative
                or PurePosixPath(relative).is_absolute()
                or any(part in {".", ".."} for part in PurePosixPath(relative).parts)
                or not isinstance(digest, str)
                or re.fullmatch(r"[0-9a-f]{64}", digest) is None
            ):
                raise FingerprintInputError(f"Pipeline manifest contains an invalid identity in {section}")
            if relative in observed:
                raise FingerprintInputError(f"Pipeline manifest repeats {relative} in {section}")
            observed.add(relative)
            normalized.append({"path": relative, "sha256": digest})
        result.append(sorted(normalized, key=lambda item: item["path"]))
    return result[0], result[1]


def _crawler_pin(root: Path) -> dict:
    path = root / "Scripts/DataPipeline/crawler-source.json"
    try:
        pin = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise FingerprintInputError(f"Crawler source pin is missing or malformed: {error}") from error
    revision = pin.get("revision")
    repository = pin.get("repository")
    mapping = pin.get("sourceMapping")
    if (
        not isinstance(repository, str)
        or not repository
        or not isinstance(revision, str)
        or re.fullmatch(r"[0-9a-f]{40}", revision) is None
        or not isinstance(mapping, dict)
    ):
        raise FingerprintInputError("Crawler source pin must include a repository, full revision, and source mapping")
    return {"repository": repository, "revision": revision, "sourceMapping": mapping}


def _scalar_inputs(toolchain: Mapping[str, str], environment: Mapping[str, str]) -> dict:
    missing = [name for name in TOOLCHAIN_FIELDS if not isinstance(toolchain.get(name), str) or not toolchain[name].strip()]
    if missing:
        raise FingerprintInputError(f"Required toolchain values are missing: {', '.join(missing)}")

    configuration = environment.get("PIKADEX_PIPELINE_CONFIGURATION", "Debug").strip()
    if not configuration:
        raise FingerprintInputError("PIKADEX_PIPELINE_CONFIGURATION cannot be empty")

    return {
        "toolchain": {name: toolchain[name].strip() for name in TOOLCHAIN_FIELDS},
        "pipeline": {
            "configuration": configuration,
            "toolPreparation": {
                "packageResolutionScheme": "DatabaseLoader",
                "packageResolutionFlags": ["-onlyUsePackageVersionsFromResolvedFile", "-skipPackageUpdates"],
                "buildSchemes": ["DatabaseLoader", "DatabaseValidator", "DatabasePipeline"],
                "destination": "generic/platform=macOS",
                "xcodeOfflineFlags": list(XCODE_OFFLINE_FLAGS),
                "commandLineOverrides": {
                    "PIKADEX_SKIP_GENERATED_DATABASE_CHECK": "YES",
                    "CODE_SIGNING_ALLOWED": "NO",
                },
                "environmentOverrides": {
                    name: environment.get(name) for name in BUILD_ENVIRONMENT_ALLOWLIST
                },
            },
        },
    }


def build_catalog_fingerprint(
    repository_root: Path,
    toolchain: Mapping[str, str],
    *,
    environment: Mapping[str, str] | None = None,
    tracked_files: Mapping[str, int] | None = None,
) -> dict:
    """Return a versioned key over tracked catalog inputs and effective build scalars."""
    root = Path(repository_root).resolve(strict=True)
    if not root.is_dir():
        raise FingerprintInputError("Repository root is not a directory")
    environment = dict(os.environ if environment is None else environment)
    tracked = dict(_tracked_file_modes(root) if tracked_files is None else tracked_files)

    if tracked_files is None:
        untracked = _untracked_relevant_files(root)
        if untracked:
            raise FingerprintInputError(f"Untracked catalog input must be reviewed before fingerprinting: {untracked[0]}")

    selected = _selected_paths(tracked)
    dependencies = [_read_dependency(root, relative, tracked[relative]) for relative in selected]
    reviewed_inputs, model_inputs = _manifest_identities(root)
    crawler = _crawler_pin(root)
    scalars = _scalar_inputs(toolchain, environment)
    package_lock = next(item for item in dependencies if item["path"] == "Scripts/DataPipeline/Package.resolved")
    manifest = next(item for item in dependencies if item["path"] == "Scripts/DataPipeline/pipeline-manifest.json")

    identity = {
        "schemaVersion": 1,
        "dependencies": dependencies,
        "reviewedInputs": reviewed_inputs,
        "modelInputs": model_inputs,
        "crawler": crawler,
        "canonicalPackageLockSha256": package_lock["sha256"],
        "pipelineManifestSha256": manifest["sha256"],
        "scalars": scalars,
    }
    encoded = json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    digest = hashlib.sha256(encoded).hexdigest()
    return {
        "key": FINGERPRINT_PREFIX + digest,
        "sha256": digest,
        "identity": identity,
    }


def _lstat_regular_file(path: Path, owner_uid: int) -> os.stat_result:
    try:
        information = path.lstat()
    except OSError as error:
        if error.errno == errno.ENOENT:
            raise CacheCandidateRejected(f"Cache payload file is missing: {path.name}") from error
        raise CacheCandidateInfrastructureError(f"Could not inspect cache payload file {path.name}: {error}") from error
    if not stat.S_ISREG(information.st_mode) or information.st_uid != owner_uid or information.st_nlink != 1:
        raise CacheCandidateRejected(f"Cache payload file is unsafe: {path.name}")
    if information.st_mode & 0o022:
        raise CacheCandidateRejected(f"Cache payload file is writable by another user: {path.name}")
    return information


def _read_no_follow(
    path: Path,
    owner_uid: int,
    *,
    max_bytes: int = MAX_CACHE_METADATA_BYTES,
) -> bytes:
    information = _lstat_regular_file(path, owner_uid)
    if information.st_size > max_bytes:
        raise CacheCandidateRejected(f"Cache payload file exceeds the {max_bytes}-byte read limit: {path.name}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as error:
        if error.errno in {errno.ENOENT, errno.ELOOP}:
            raise CacheCandidateRejected(f"Could not safely open cache payload file: {path.name}") from error
        raise CacheCandidateInfrastructureError(f"Could not open cache payload file {path.name}: {error}") from error
    try:
        opened = os.fstat(descriptor)
        try:
            current = path.lstat()
        except OSError as error:
            if error.errno == errno.ENOENT:
                raise CacheCandidateRejected(f"Cache payload file disappeared while opening: {path.name}") from error
            raise CacheCandidateInfrastructureError(f"Could not recheck cache payload file {path.name}: {error}") from error
        if (
            not stat.S_ISREG(opened.st_mode)
            or opened.st_ino != current.st_ino
            or opened.st_dev != current.st_dev
            or opened.st_uid != owner_uid
            or opened.st_nlink != 1
            or opened.st_mode & 0o022
        ):
            raise CacheCandidateRejected(f"Cache payload file changed while opening: {path.name}")
        if opened.st_size > max_bytes:
            raise CacheCandidateRejected(f"Cache payload file exceeds the {max_bytes}-byte read limit: {path.name}")
        try:
            with os.fdopen(descriptor, "rb", closefd=False) as source:
                data = source.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise CacheCandidateRejected(
                    f"Cache payload file exceeds the {max_bytes}-byte read limit: {path.name}"
                )
            return data
        except OSError as error:
            raise CacheCandidateInfrastructureError(f"Could not read cache payload file {path.name}: {error}") from error
    finally:
        os.close(descriptor)


def _hash_no_follow(path: Path, owner_uid: int) -> tuple[str, int]:
    _lstat_regular_file(path, owner_uid)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as error:
        if error.errno in {errno.ENOENT, errno.ELOOP}:
            raise CacheCandidateRejected("Could not safely open cached database") from error
        raise CacheCandidateInfrastructureError(f"Could not open cached database: {error}") from error
    digest = hashlib.sha256()
    size = 0
    try:
        opened = os.fstat(descriptor)
        try:
            current = path.lstat()
        except OSError as error:
            if error.errno == errno.ENOENT:
                raise CacheCandidateRejected("Cached database disappeared while opening") from error
            raise CacheCandidateInfrastructureError(f"Could not recheck cached database: {error}") from error
        if (
            not stat.S_ISREG(opened.st_mode)
            or opened.st_ino != current.st_ino
            or opened.st_dev != current.st_dev
            or opened.st_uid != owner_uid
            or opened.st_nlink != 1
            or opened.st_mode & 0o022
        ):
            raise CacheCandidateRejected("Cached database changed while opening")
        try:
            with os.fdopen(descriptor, "rb", closefd=False) as source:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    digest.update(chunk)
                    size += len(chunk)
        except OSError as error:
            raise CacheCandidateInfrastructureError(f"Could not read cached database: {error}") from error
    finally:
        os.close(descriptor)
    return digest.hexdigest(), size


def _same_file_state(before: os.stat_result, after: os.stat_result) -> bool:
    return (
        before.st_dev == after.st_dev
        and before.st_ino == after.st_ino
        and before.st_uid == after.st_uid
        and before.st_nlink == after.st_nlink == 1
        and before.st_size == after.st_size
        and before.st_mtime_ns == after.st_mtime_ns
        and before.st_ctime_ns == after.st_ctime_ns
    )


def inspect_candidate_file(
    path: Path,
    expected_sha256: str,
    expected_bytes: int,
    *,
    owner_uid: int | None = None,
) -> dict:
    """Check a validated candidate's bytes, file identity, and SQLite sidecars."""
    path = Path(path)
    owner_uid = os.getuid() if owner_uid is None else owner_uid
    before = _lstat_regular_file(path, owner_uid)
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = Path(str(path) + suffix)
        try:
            sidecar.lstat()
        except FileNotFoundError:
            continue
        except OSError as error:
            raise CacheCandidateInfrastructureError(
                f"Could not inspect candidate sidecar {sidecar.name}: {error}"
            ) from error
        raise CacheCandidateRejected(f"Candidate database has a SQLite sidecar: {sidecar.name}")

    observed_sha256, observed_bytes = _hash_no_follow(path, owner_uid)
    after = _lstat_regular_file(path, owner_uid)
    if not _same_file_state(before, after):
        raise CacheCandidateRejected("Candidate database changed while it was inspected")
    if observed_sha256 != expected_sha256 or observed_bytes != expected_bytes:
        raise CacheCandidateRejected("Candidate database digest or size differs from validated evidence")
    return {
        "sha256": observed_sha256,
        "bytes": observed_bytes,
        "fileIdentity": {"device": before.st_dev, "inode": before.st_ino},
    }


def _open_parent_at_root(
    path: Path,
    repository_root: Path,
    *,
    create_missing: bool,
    source: bool,
) -> tuple[int, str]:
    """Open a checkout-relative parent directory without following symlinks."""
    path = Path(path)
    repository_root = Path(repository_root)
    if not path.is_absolute() or not repository_root.is_absolute() or ".." in path.parts:
        raise CacheCandidateInfrastructureError("Candidate copy paths must be absolute and checkout-relative")
    try:
        relative = path.relative_to(repository_root)
    except ValueError as error:
        raise CacheCandidateInfrastructureError("Candidate copy path is outside the repository") from error
    if not relative.parts or relative.name in {"", ".", ".."}:
        raise CacheCandidateInfrastructureError("Candidate copy path has no file name")

    directory_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        root_descriptor = os.open(repository_root.resolve(strict=True), directory_flags)
    except OSError as error:
        raise CacheCandidateInfrastructureError(f"Could not safely open repository root: {error}") from error
    current_descriptor = root_descriptor
    try:
        root_state = os.fstat(root_descriptor)
        if (
            not stat.S_ISDIR(root_state.st_mode)
            or root_state.st_uid != os.getuid()
            or root_state.st_mode & 0o022
        ):
            raise CacheCandidateInfrastructureError("Repository root is not a private, owned directory")
        for component in relative.parts[:-1]:
            try:
                child_descriptor = os.open(component, directory_flags, dir_fd=current_descriptor)
            except FileNotFoundError as error:
                if source or not create_missing:
                    raise CacheCandidateRejected("Cached candidate parent directory disappeared") from error
                try:
                    os.mkdir(component, mode=0o700, dir_fd=current_descriptor)
                except FileExistsError:
                    pass
                try:
                    child_descriptor = os.open(component, directory_flags, dir_fd=current_descriptor)
                except OSError as open_error:
                    raise CacheCandidateInfrastructureError(
                        f"Could not safely create candidate destination directory: {open_error}"
                    ) from open_error
            except OSError as error:
                if source and error.errno in {errno.ELOOP, errno.ENOTDIR}:
                    raise CacheCandidateRejected("Cached candidate has an unsafe parent directory") from error
                raise CacheCandidateInfrastructureError(
                    f"Could not safely traverse candidate copy directory: {error}"
                ) from error
            try:
                child_state = os.fstat(child_descriptor)
                if (
                    not stat.S_ISDIR(child_state.st_mode)
                    or child_state.st_uid != os.getuid()
                    or child_state.st_mode & 0o022
                ):
                    if source:
                        raise CacheCandidateRejected("Cached candidate has a non-directory parent")
                    raise CacheCandidateInfrastructureError("Candidate destination parent is not a directory")
            except BaseException:
                os.close(child_descriptor)
                raise
            if current_descriptor != root_descriptor:
                os.close(current_descriptor)
            current_descriptor = child_descriptor
        if current_descriptor != root_descriptor:
            os.close(root_descriptor)
        return current_descriptor, relative.name
    except BaseException:
        if current_descriptor != root_descriptor:
            os.close(current_descriptor)
        os.close(root_descriptor)
        raise


def _require_parent_identity(
    path: Path,
    repository_root: Path,
    open_parent_descriptor: int,
    *,
    source: bool,
) -> None:
    current_descriptor, _ = _open_parent_at_root(
        path,
        repository_root,
        create_missing=False,
        source=source,
    )
    try:
        original = os.fstat(open_parent_descriptor)
        current = os.fstat(current_descriptor)
        if (original.st_dev, original.st_ino) != (current.st_dev, current.st_ino):
            if source:
                raise CacheCandidateRejected("Cached candidate parent directory changed during copy")
            raise CacheCandidateInfrastructureError("Candidate destination parent changed during copy")
    finally:
        os.close(current_descriptor)


def _copy_database_no_follow(
    source_path: Path,
    destination_path: Path,
    owner_uid: int,
    repository_root: Path,
    *,
    source_root: Path | None = None,
    destination_root: Path | None = None,
    expected_sha256: str | None = None,
    expected_bytes: int | None = None,
) -> tuple[str, int]:
    """Copy stable database bytes through handles rooted in trusted directories."""
    source_root = Path(source_root) if source_root is not None else Path(repository_root)
    destination_root = Path(destination_root) if destination_root is not None else Path(repository_root)
    before = _lstat_regular_file(source_path, owner_uid)
    source_parent_descriptor, source_name = _open_parent_at_root(
        source_path,
        source_root,
        create_missing=False,
        source=True,
    )
    try:
        destination_parent_descriptor, destination_name = _open_parent_at_root(
            destination_path,
            destination_root,
            create_missing=True,
            source=False,
        )
    except BaseException:
        os.close(source_parent_descriptor)
        raise

    source_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        source_descriptor = os.open(source_name, source_flags, dir_fd=source_parent_descriptor)
    except OSError as error:
        os.close(source_parent_descriptor)
        os.close(destination_parent_descriptor)
        if error.errno in {errno.ENOENT, errno.ELOOP, errno.ENOTDIR}:
            raise CacheCandidateRejected("Could not safely open generated database") from error
        raise CacheCandidateInfrastructureError(f"Could not open generated database: {error}") from error

    destination_descriptor = None
    digest = hashlib.sha256()
    size = 0
    destination_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        opened = os.fstat(source_descriptor)
        if not _same_file_state(before, opened) or opened.st_mode & 0o022:
            raise CacheCandidateRejected("Generated database changed while opening")
        try:
            destination_descriptor = os.open(
                destination_name,
                destination_flags,
                0o600,
                dir_fd=destination_parent_descriptor,
            )
        except OSError as error:
            raise CacheCandidateInfrastructureError(f"Could not create cache candidate copy: {error}") from error
        with os.fdopen(source_descriptor, "rb", closefd=False) as source:
            with os.fdopen(destination_descriptor, "wb", closefd=False) as destination:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    destination.write(chunk)
                    digest.update(chunk)
                    size += len(chunk)
                destination.flush()
                os.fsync(destination_descriptor)
        after_open = os.fstat(source_descriptor)
        after_path = os.stat(source_name, dir_fd=source_parent_descriptor, follow_symlinks=False)
        if not _same_file_state(opened, after_open) or not _same_file_state(opened, after_path):
            raise CacheCandidateRejected("Generated database changed while it was copied")
        destination_state = os.fstat(destination_descriptor)
        destination_entry = os.stat(
            destination_name,
            dir_fd=destination_parent_descriptor,
            follow_symlinks=False,
        )
        if not _same_file_state(destination_state, destination_entry):
            raise CacheCandidateInfrastructureError("Candidate destination changed while it was copied")
        copied_sha256 = digest.hexdigest()
        if expected_sha256 is not None and (
            copied_sha256 != expected_sha256 or size != expected_bytes
        ):
            raise CacheCandidateRejected(
                "Cached candidate changed while it was copied into the verification work area"
            )
        _require_parent_identity(source_path, source_root, source_parent_descriptor, source=True)
        _require_parent_identity(destination_path, destination_root, destination_parent_descriptor, source=False)
    except BaseException:
        if destination_descriptor is not None:
            try:
                created = os.fstat(destination_descriptor)
                current = os.stat(
                    destination_name,
                    dir_fd=destination_parent_descriptor,
                    follow_symlinks=False,
                )
                if (created.st_dev, created.st_ino) == (current.st_dev, current.st_ino):
                    os.unlink(destination_name, dir_fd=destination_parent_descriptor)
            except OSError:
                pass
        raise
    finally:
        if destination_descriptor is not None:
            os.close(destination_descriptor)
        os.close(source_descriptor)
        os.close(source_parent_descriptor)
        os.close(destination_parent_descriptor)

    return digest.hexdigest(), size


def _write_new_file(path: Path, data: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags, 0o600)
    try:
        with os.fdopen(descriptor, "wb", closefd=False) as destination:
            destination.write(data)
            destination.flush()
            os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _payload_entries(payload_root: Path, owner_uid: int) -> set[str]:
    try:
        information = payload_root.lstat()
    except OSError as error:
        if error.errno == errno.ENOENT:
            raise CacheCandidateRejected("Cache payload directory is missing") from error
        raise CacheCandidateInfrastructureError(f"Could not inspect cache payload directory: {error}") from error
    if not stat.S_ISDIR(information.st_mode) or information.st_uid != owner_uid or information.st_mode & 0o022:
        raise CacheCandidateRejected("Cache payload path is not a private, owned directory")
    try:
        return {entry.name for entry in os.scandir(payload_root)}
    except OSError as error:
        if error.errno == errno.ENOENT:
            raise CacheCandidateRejected("Cache payload directory disappeared during inspection") from error
        raise CacheCandidateInfrastructureError(f"Could not enumerate cache payload: {error}") from error


def _validate_generation_provenance(generation: object) -> dict[str, str]:
    if not isinstance(generation, dict) or set(generation) != GENERATION_METADATA_KEYS:
        raise CacheCandidateRejected("Cache generation provenance has an unexpected shape")
    digest_fields = {
        "sourceCommit": r"[0-9a-f]{40}",
        "pipelineManifestSha256": r"[0-9a-f]{64}",
        "crawlerRevision": r"[0-9a-f]{40}",
        "semanticDigest": r"[0-9a-f]{64}",
        "workflowRunId": r"[1-9][0-9]*",
        "workflowRunAttempt": r"[1-9][0-9]*",
    }
    for field, pattern in digest_fields.items():
        value = generation[field]
        if not isinstance(value, str) or re.fullmatch(pattern, value) is None:
            raise CacheCandidateRejected(f"Cache generation provenance has an invalid {field}")
    return generation


def reconcile_generation_provenance(
    generation: object,
    fingerprint: Mapping[str, object],
    validation_report: object,
) -> dict[str, str]:
    """Compare cached generation claims with current inputs and fresh validation."""
    generation = _validate_generation_provenance(generation)
    identity = fingerprint.get("identity")
    if not isinstance(identity, dict):
        raise CacheCandidateRejected("Current catalog fingerprint has no input inventory")

    dependencies = identity.get("dependencies")
    if not isinstance(dependencies, list):
        raise CacheCandidateRejected("Current catalog fingerprint has no dependency inventory")
    manifest_digests = [
        item.get("sha256")
        for item in dependencies
        if isinstance(item, dict) and item.get("path") == "Scripts/DataPipeline/pipeline-manifest.json"
    ]
    current_manifest_digest = identity.get("pipelineManifestSha256")
    if (
        len(manifest_digests) != 1
        or not isinstance(current_manifest_digest, str)
        or manifest_digests[0] != current_manifest_digest
        or generation["pipelineManifestSha256"] != current_manifest_digest
    ):
        raise CacheCandidateRejected("Cached generation manifest digest does not match the current fingerprint")

    crawler = identity.get("crawler")
    current_crawler_revision = crawler.get("revision") if isinstance(crawler, dict) else None
    if generation["crawlerRevision"] != current_crawler_revision:
        raise CacheCandidateRejected("Cached generation crawler revision does not match the current fingerprint")

    if (
        not isinstance(validation_report, dict)
        or validation_report.get("databaseRole") != "candidate"
        or validation_report.get("passed") is not True
    ):
        raise CacheCandidateRejected("Fresh candidate validation evidence is incomplete or unsuccessful")
    semantic_digest = validation_report.get("semanticDigest")
    if (
        not isinstance(semantic_digest, str)
        or re.fullmatch(r"[0-9a-f]{64}", semantic_digest) is None
        or generation["semanticDigest"] != semantic_digest
    ):
        raise CacheCandidateRejected("Cached generation semantic digest does not match fresh validation")
    return generation


def inspect_cache_payload(
    payload_root: Path,
    expected_key: str,
    *,
    owner_uid: int | None = None,
) -> dict:
    """Check payload structure and byte provenance without opening the database."""
    payload_root = Path(payload_root)
    owner_uid = os.getuid() if owner_uid is None else owner_uid
    entries = _payload_entries(payload_root, owner_uid)
    if entries != {"Pokedex.sqlite", "metadata.json"}:
        raise CacheCandidateRejected("Cache payload has missing or unexpected files")

    metadata_path = payload_root / "metadata.json"
    database_path = payload_root / "Pokedex.sqlite"
    try:
        metadata = json.loads(_read_no_follow(metadata_path, owner_uid).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise CacheCandidateRejected("Cache provenance metadata is malformed") from error
    if not isinstance(metadata, dict) or set(metadata) != {"schemaVersion", "fingerprint", "candidate", "generation"}:
        raise CacheCandidateRejected("Cache provenance metadata has an unexpected shape")
    if metadata.get("schemaVersion") != CACHE_PAYLOAD_SCHEMA_VERSION:
        raise CacheCandidateRejected("Cache payload schema version is unsupported")
    if metadata.get("fingerprint") != expected_key:
        raise CacheCandidateRejected("Cache payload fingerprint does not match the requested key")

    candidate = metadata.get("candidate")
    generation = metadata.get("generation")
    if (
        not isinstance(candidate, dict)
        or set(candidate) != {"path", "sha256", "bytes"}
        or candidate.get("path") != "Pokedex.sqlite"
        or not isinstance(candidate.get("sha256"), str)
        or re.fullmatch(r"[0-9a-f]{64}", candidate["sha256"]) is None
        or not isinstance(candidate.get("bytes"), int)
        or candidate["bytes"] <= 0
    ):
        raise CacheCandidateRejected("Cache candidate metadata is malformed")
    generation = _validate_generation_provenance(generation)

    observed_hash, observed_size = _hash_no_follow(database_path, owner_uid)
    if observed_hash != candidate["sha256"] or observed_size != candidate["bytes"]:
        raise CacheCandidateRejected("Cached database digest or size does not match its provenance")
    return {
        "candidate": database_path,
        "sha256": observed_hash,
        "bytes": observed_size,
        "generation": generation,
        "metadata": metadata,
    }


def copy_cached_candidate(
    source_path: Path,
    destination_path: Path,
    expected_sha256: str,
    expected_bytes: int,
    *,
    repository_root: Path,
    destination_root: Path | None = None,
    owner_uid: int | None = None,
) -> dict:
    """Copy validated cache bytes into the runner-owned candidate location."""
    owner_uid = os.getuid() if owner_uid is None else owner_uid
    source_path = Path(source_path)
    destination_path = Path(destination_path)
    digest, size = _copy_database_no_follow(
        source_path,
        destination_path,
        owner_uid,
        repository_root,
        destination_root=destination_root,
        expected_sha256=expected_sha256,
        expected_bytes=expected_bytes,
    )
    return {"sha256": digest, "bytes": size}


def write_cache_payload(
    candidate_path: Path,
    payload_root: Path,
    fingerprint_key: str,
    generation_provenance: Mapping[str, object],
    *,
    repository_root: Path,
    expected_sha256: str,
    expected_bytes: int,
    source_root: Path | None = None,
    owner_uid: int | None = None,
) -> dict:
    """Write a standalone database and its minimal provenance to an empty payload directory."""
    owner_uid = os.getuid() if owner_uid is None else owner_uid
    candidate_path = Path(candidate_path)
    payload_root = Path(payload_root)
    if (not isinstance(expected_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_sha256)
            or type(expected_bytes) is not int or expected_bytes < 1):
        raise CacheCandidateRejected("Cache publication requires a verified legacy digest and byte count")
    generation_provenance = _validate_generation_provenance(dict(generation_provenance))
    _lstat_regular_file(candidate_path, owner_uid)
    for suffix in ("-wal", "-shm", "-journal"):
        if os.path.lexists(str(candidate_path) + suffix):
            raise CacheCandidateRejected(f"Generated database is not standalone: {candidate_path.name}{suffix}")

    if payload_root.exists() or payload_root.is_symlink():
        payload_info = payload_root.lstat()
        if (
            not stat.S_ISDIR(payload_info.st_mode)
            or payload_info.st_uid != owner_uid
            or payload_info.st_mode & 0o022
        ):
            raise CacheCandidateRejected("Cache payload destination is not a private, owned directory")
    else:
        payload_root.mkdir(mode=0o700)
    if _payload_entries(payload_root, owner_uid):
        raise CacheCandidateRejected("Refusing to overwrite a nonempty cache payload directory")
    database_descriptor, database_temporary_name = tempfile.mkstemp(prefix=".Pokedex.sqlite.tmp.", dir=payload_root)
    os.close(database_descriptor)
    temporary_db = Path(database_temporary_name)
    temporary_db.unlink()
    payload_db = payload_root / "Pokedex.sqlite"
    payload_meta = payload_root / "metadata.json"
    digest, size = _copy_database_no_follow(
        candidate_path,
        temporary_db,
        owner_uid,
        repository_root,
        source_root=source_root,
        expected_sha256=expected_sha256,
        expected_bytes=expected_bytes,
    )
    if size <= 0:
        temporary_db.unlink()
        raise CacheCandidateRejected("Generated database is empty")
    metadata = {
        "schemaVersion": CACHE_PAYLOAD_SCHEMA_VERSION,
        "fingerprint": fingerprint_key,
        "candidate": {"path": "Pokedex.sqlite", "sha256": digest, "bytes": size},
        "generation": dict(generation_provenance),
    }
    metadata_descriptor, metadata_temporary_name = tempfile.mkstemp(prefix=".metadata.json.tmp.", dir=payload_root)
    os.close(metadata_descriptor)
    temporary_meta = Path(metadata_temporary_name)
    temporary_meta.unlink()
    try:
        os.replace(temporary_db, payload_db)
        _write_new_file(
            temporary_meta,
            (json.dumps(metadata, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8"),
        )
        os.replace(temporary_meta, payload_meta)
    except BaseException:
        for path in (temporary_db, temporary_meta, payload_db, payload_meta):
            try:
                path.unlink()
            except FileNotFoundError:
                pass
        raise
    return inspect_cache_payload(payload_root, fingerprint_key, owner_uid=owner_uid)


def prepare_cache_staging(repository_root: Path, *, owner_uid: int | None = None) -> Path:
    """Create the fixed restore directory after checking its containment and ownership."""
    owner_uid = os.getuid() if owner_uid is None else owner_uid
    root = Path(repository_root).resolve(strict=True)
    relative = PurePosixPath(CACHE_PAYLOAD_RELATIVE_PATH)
    if relative.is_absolute() or any(part in {".", ".."} for part in relative.parts):
        raise CacheStagingUnavailable("Cache staging path must remain repository-relative")

    cache_root = root / "build" / "ci-catalog-cache"
    payload = cache_root / "payload"
    for path in (root / "build", cache_root, payload):
        if path.exists() or path.is_symlink():
            try:
                information = path.lstat()
            except OSError as error:
                raise CacheStagingUnavailable(f"Could not inspect cache staging path: {error}") from error
            expected_type = stat.S_ISDIR(information.st_mode)
            if not expected_type or stat.S_ISLNK(information.st_mode) or information.st_uid != owner_uid:
                raise CacheStagingUnavailable(f"Cache staging component is unsafe: {path}")
            if information.st_mode & 0o022:
                raise CacheStagingUnavailable(f"Cache staging component is writable by another user: {path}")
        else:
            try:
                path.mkdir(mode=0o700)
            except OSError as error:
                raise CacheStagingUnavailable(f"Could not create cache staging path: {error}") from error

    marker = cache_root / CACHE_STAGING_MARKER
    if os.path.lexists(marker):
        try:
            marker_info = marker.lstat()
        except OSError as error:
            raise CacheStagingUnavailable(f"Could not inspect cache staging marker: {error}") from error
        if not stat.S_ISREG(marker_info.st_mode) or marker_info.st_uid != owner_uid:
            raise CacheStagingUnavailable("Cache staging marker is unsafe")
        try:
            marker_text = _read_no_follow(marker, owner_uid).decode("utf-8")
        except (CacheCandidateRejected, UnicodeError) as error:
            raise CacheStagingUnavailable(f"Could not read cache staging marker: {error}") from error
        if marker_text != CACHE_STAGING_MARKER_CONTENT:
            raise CacheStagingUnavailable("Cache staging marker has unexpected contents")
    else:
        try:
            _write_new_file(marker, CACHE_STAGING_MARKER_CONTENT.encode("utf-8"))
        except OSError as error:
            raise CacheStagingUnavailable(f"Could not create cache staging marker: {error}") from error

    try:
        entries = _payload_entries(payload, owner_uid)
    except (CacheCandidateRejected, CacheCandidateInfrastructureError) as error:
        raise CacheStagingUnavailable(f"Cache staging payload is unsafe: {error}") from error
    if entries:
        raise CacheStagingUnavailable("Cache staging payload is not empty before restore")
    return payload


def clear_partial_cache_payload(repository_root: Path, *, owner_uid: int | None = None) -> Path:
    """Remove partial restore entries only from the marked, private cache directory."""
    owner_uid = os.getuid() if owner_uid is None else owner_uid
    root = Path(repository_root).resolve(strict=True)
    cache_root = root / "build" / "ci-catalog-cache"
    payload = cache_root / "payload"
    try:
        for path in (root / "build", cache_root, payload):
            information = path.lstat()
            if (
                not stat.S_ISDIR(information.st_mode)
                or information.st_uid != owner_uid
                or information.st_mode & 0o022
            ):
                raise CacheStagingUnavailable(f"Cache staging component is unsafe: {path}")
        marker = cache_root / CACHE_STAGING_MARKER
        marker_information = marker.lstat()
        if not stat.S_ISREG(marker_information.st_mode) or marker_information.st_uid != owner_uid:
            raise CacheStagingUnavailable("Cache staging marker is unsafe")
        marker_contents = _read_no_follow(marker, owner_uid).decode("utf-8")
    except (OSError, UnicodeError, CacheCandidateRejected) as error:
        raise CacheStagingUnavailable(f"Could not verify cache staging ownership: {error}") from error
    if marker_contents != CACHE_STAGING_MARKER_CONTENT:
        raise CacheStagingUnavailable("Cache staging marker has unexpected contents")

    try:
        entries = list(os.scandir(payload))
    except OSError as error:
        raise CacheStagingUnavailable(f"Could not enumerate partial cache restore: {error}") from error
    for entry in entries:
        try:
            information = entry.stat(follow_symlinks=False)
            if stat.S_ISDIR(information.st_mode):
                raise CacheStagingUnavailable("Refusing to clear a nested directory from cache payload")
            os.unlink(entry.path)
        except OSError as error:
            raise CacheStagingUnavailable(f"Could not clear partial cache restore entry: {error}") from error
    try:
        with os.scandir(payload) as remaining:
            if next(remaining, None) is not None:
                raise CacheStagingUnavailable("Cache payload remains nonempty after clearing partial restore")
    except OSError as error:
        raise CacheStagingUnavailable(f"Could not verify cleared cache payload: {error}") from error
    return payload


def classify_cache_restore(
    step_outcome: str,
    cache_hit: str,
    primary_key: str,
    matched_key: str,
    expected_key: str,
    *,
    forced: bool = False,
) -> dict:
    """Record raw restore values and accept only a complete exact-key observation."""
    observation = {
        "stepOutcome": step_outcome,
        "cacheHit": cache_hit,
        "primaryKey": primary_key,
        "matchedKey": matched_key,
        "expectedKey": expected_key,
        "forced": forced,
    }
    if forced:
        return {**observation, "status": "bypassed", "accepted": False}
    if step_outcome == "skipped":
        return {**observation, "status": "not_run", "accepted": False}
    if step_outcome != "success":
        return {**observation, "status": "step_failure", "accepted": False}
    if matched_key and matched_key != expected_key:
        return {**observation, "status": "partial_match_rejected", "accepted": False}
    if cache_hit == "true" and primary_key == expected_key and matched_key == expected_key:
        return {**observation, "status": "exact_hit", "accepted": True}
    if cache_hit == "true" or matched_key == expected_key:
        return {**observation, "status": "inconsistent_observation", "accepted": False}
    return {**observation, "status": "no_exact_match_unclassified", "accepted": False}


def classify_cache_publication(
    *,
    attempted: bool,
    step_outcome: str,
    key: str,
    action_log: str | None = None,
    lookup_key: str | None = None,
) -> dict:
    """Avoid treating a successful save step or cache lookup as publication proof."""
    result = {"attempted": attempted, "stepOutcome": step_outcome, "key": key}
    if not attempted:
        return {**result, "status": "not_attempted"}

    log = action_log or ""
    if f"Cache saved with key: {key}" in log:
        return {**result, "status": "confirmed_publication"}
    lower = log.lower()
    if "already exists" in lower or "not saving cache" in lower:
        return {**result, "status": "existing_or_concurrent_conflict"}
    if "failed to save cache" in lower or "cache service error" in lower:
        return {**result, "status": "confirmed_service_failure"}
    if lookup_key == key:
        return {**result, "status": "entry_available_unattributed"}
    if step_outcome != "success":
        return {**result, "status": "step_failure_unclassified"}
    return {**result, "status": "unconfirmed"}
