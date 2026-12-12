"""Qualify a closed partial Pokémon catalog against the independent legacy capture."""

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import ExitStack, closing
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Scripts.move_reference_projection import (
    FAMILIES, MOVE_INPUT_PREFIXES, MOVE_INPUTS, legacy_move_rows, native_move_rows, write_move_rows,
)
from Scripts.pokemon_reference_native import NativeRows, SCOPE, native_schema
from Scripts.pokemon_reference_projection import (
    Projection, encode, finding_changes, finding_entries, legacy_rows, project, write_pokemon_rows,
)

# Recorded before the generator or its dependencies changed. The input manifest pins
# every reviewed export and the legacy model, including the eleven external inputs.
FROZEN_MANIFEST = "5132256cccf4b12070ace8a8c263946b9bf71781bbe258cb283c3987f0c28008"
FROZEN_PIPELINE_MANIFEST = "994c2e9b6bcf567e7233fc6a3cb0d1796e60325fb113ec5fe754afa7839ae1ec"
FROZEN_CRAWLER_SOURCE = "439df1b899496f77ecb80ad4a990a09deedd1f4e835abac2e1de2cf0bcefa916"
# All six ordered reads were independently reproduced with the original PokedexCore
# framework and the Pokedex.sqlite identified by the original capture manifest.
FROZEN_TYPED_READS = "4360c300d630052a1a83ccde0ef26af93634c7b59b842ca240aa6578a0a52116"
CATALOG_NAME = "PokemonReference.sqlite"
# The companion was derived from the same original snapshot and ordered database reads.
FROZEN_MOVE_MANIFEST = "6ed53534a04fdc8584c98b5069e88aad281b2d1dddcae537a222265083aae322"
METRIC_LEVELS = ("total", "byFamily", "byDataset", "byFamilyAndDataset")


def companion_path(previous):
    return previous.parent.parent / "MoveReferenceBaseline" / "projection-manifest.json"


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_json(path):
    return json.loads(path.read_bytes())


def checked(path, expected, label):
    data = path.read_bytes() if path.is_file() and not path.is_symlink() else None
    if data is None or hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"{label} checksum mismatch: {path.name}")
    return data


def load_baseline(path):
    doc = json.loads(checked(path, FROZEN_MANIFEST, "frozen projection manifest"))
    names = {"project.py", "projection-definition.json", "finding-multisets.json", "scarlet-doduo.json"}
    if set(doc["artifactSHA256"]) != names:
        raise ValueError("incomplete frozen artifact inventory")
    artifacts = {name: checked(path.with_name(name), checksum, "frozen " + name)
                 for name, checksum in doc["artifactSHA256"].items()}
    original = json.loads(checked(path.with_name("manifest.json"), doc["baselineManifestSHA256"], "original capture manifest"))
    if (original["semanticDigest"] != doc["semanticDigest"] or original["sourceCommit"] != doc["originalCommit"]
            or original["provenanceSha256"]["original-inputs-and-tools.json"] != doc["inputIdentitySHA256"]):
        raise ValueError("inconsistent frozen source or input provenance")
    return {"manifest": doc, "original": original, "definition": json.loads(artifacts["projection-definition.json"]),
            "findings": json.loads(artifacts["finding-multisets.json"]), "doduo": json.loads(artifacts["scarlet-doduo.json"]),
            "typedReads": json.loads(checked(path.with_name("typed-reads.json"), FROZEN_TYPED_READS, "frozen typed reads"))}


def load_move_baseline(path, previous):
    """Authenticate the companion and join its provenance to the original capture."""
    doc = json.loads(checked(path, FROZEN_MOVE_MANIFEST, "frozen move projection manifest"))
    names = {"derive.py", "projection-definition.json", "finding-multisets.json", "CaptureReads.swift", "typed-reads.json"}
    if set(doc["artifactSHA256"]) != names:
        raise ValueError("incomplete frozen move artifact inventory")
    artifacts = {name: checked(path.with_name(name), checksum, "frozen " + name)
                 for name, checksum in doc["artifactSHA256"].items()}
    definition = json.loads(artifacts["projection-definition.json"])
    if (doc["projectionVersion"] != 2 or definition["version"] != 2
            or doc["previousProjectionSHA256"] != FROZEN_MANIFEST
            or definition["datasetIndex"] != previous["definition"]["datasetIndex"]
            or definition["families"] != list(FAMILIES.values())
            or any(doc[key] != previous["manifest"][key] for key in
                   ("originalCommit", "crawlerRevision", "inputIdentitySHA256", "semanticDigest", "baselineManifestSHA256"))):
        raise ValueError("inconsistent frozen move projection provenance")
    return {"manifest": doc, "definition": definition, "findings": json.loads(artifacts["finding-multisets.json"]),
            "typedReads": json.loads(artifacts["typed-reads.json"])}


def check_reviewed_inputs(repo, crawlers, baseline):
    metadata = repo / "Scripts/DataPipeline"
    checked(metadata / "pipeline-manifest.json", FROZEN_PIPELINE_MANIFEST, "reviewed input manifest")
    checked(metadata / "crawler-source.json", FROZEN_CRAWLER_SOURCE, "crawler source")
    revision = read_json(metadata / "crawler-source.json")["revision"]
    if revision != baseline["manifest"]["crawlerRevision"]:
        raise ValueError("crawler source differs from frozen revision")
    head = subprocess.check_output(["git", "-C", str(crawlers), "rev-parse", "HEAD"], text=True).strip()
    if head != revision:
        raise ValueError(f"crawler checkout must be at reviewed revision {revision}, found {head}")


def artifact(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size == 0:
        raise ValueError(f"expected a closed nonempty regular file: {path}")
    for suffix in ("-wal", "-shm", "-journal"):
        if os.path.lexists(str(path) + suffix):
            raise ValueError(f"SQLite sidecar beside closed catalog: {path.name}{suffix}")
    return {"sha256": sha256(path), "bytes": path.stat().st_size}


def compare_metrics(actual, frozen):
    """Keep expected and observed count/digest pairs at every changed scope."""
    changes = []

    def compare(expected, observed, scope):
        if expected == observed:
            return
        if expected is None or observed is None or "sha256" in expected:
            changes.append({"scope": scope, "expected": expected, "observed": observed})
            return
        for key in sorted(expected.keys() | observed.keys()):
            compare(expected.get(key), observed.get(key), [*scope, key])

    for level in METRIC_LEVELS:
        compare(frozen[level], actual[level], [level])
    return changes


def reconcile(expected, preflight, database, definition, scoped=False, retain_entries=False, **ownership):
    observed = finding_entries(preflight, database, definition, **ownership)
    if scoped:
        expected = [e for e in expected if e["scope"] == "projected"]
        observed = [e for e in observed if e["scope"] == "projected"]
    return {**({"observedEntries": observed} if retain_entries else {}),
            "scope": "projected" if scoped else "fullLegacy",
            "expectedOccurrences": sum(e["occurrences"] for e in expected),
            "observedOccurrences": sum(e["occurrences"] for e in observed),
            "changes": finding_changes(expected, observed)}


def verify_typed_fixture(typed, expected):
    """Match each ordered workload to the independently materialized legacy values."""
    if not isinstance(typed, dict) or typed.keys() != expected.keys():
        raise ValueError("typed workloads differ from the frozen legacy fixture")
    for workload, values in expected.items():
        # JSON distinguishes booleans from integer identifiers and preserves array order.
        if encode(typed[workload]) != encode(values):
            raise ValueError(f"typed {workload} differs from the frozen legacy fixture")


class StageFailure(subprocess.CalledProcessError):
    """Carry the tool's status and the end of its retained diagnostic log."""

    def __str__(self):
        return f"{self.cmd[1]} exited {self.returncode}: {self.stderr}"


def run_stage(tool, stage, arguments, work):
    with (work / (stage + ".log")).open("xb") as log:
        result = subprocess.run([tool, stage, *arguments], stdout=log, stderr=subprocess.STDOUT,
                                env=dict(os.environ, TMPDIR=str(work)))
    if result.returncode:
        with (work / (stage + ".log")).open("rb") as log:
            log.seek(max(0, log.seek(0, os.SEEK_END) - 4096))
            detail = log.read().decode("utf-8", errors="replace").strip()
        raise StageFailure(result.returncode, result.args, stderr=detail)


def stream_differences(work, definition, changes, writers, filename):
    """Merge changed buckets by semantic key and retain each differing payload on disk."""
    buckets = {tuple(c["scope"][1:]) for c in changes if c["scope"][0] == "byFamilyAndDataset"}
    with ExitStack() as stack:
        projections = []
        for writer in writers:
            projection = stack.enter_context(Projection(definition["families"], definition["datasetIndex"], work))
            def collect(family, game, kind, key, value):
                if (family, game, kind) in buckets:
                    projection.emit(family, game, kind, key, value)
            writer(collect)
            projections.append(projection)
        count = 0
        with (work / filename).open("xb") as output:
            for bucket in sorted(buckets):
                legacy, native = (p.entries(bucket) for p in projections)
                left, right = next(legacy, None), next(native, None)
                while left is not None or right is not None:
                    key = min(row[0] for row in (left, right) if row is not None)
                    before = after = None
                    if left is not None and left[0] == key:
                        before = left[1]
                        left = next(legacy, None)
                    if right is not None and right[0] == key:
                        after = right[1]
                        right = next(native, None)
                    if before != after:
                        diff = {"identity": [*bucket, json.loads(key[:-1])]}
                        if before is not None:
                            diff["legacy"] = json.loads(before)
                        if after is not None:
                            diff["native"] = json.loads(after)
                        output.write(encode(diff) + b"\n")
                        count += 1
        return count


def record_differences(work, definition, rows, changes):
    def legacy(emit):
        write_pokemon_rows(definition, lambda entity: legacy_rows(work, entity), emit)
    def native(emit):
        write_pokemon_rows(definition, rows.records, emit)
    return stream_differences(work, definition, changes, (legacy, native), "legacy-native-differences.jsonl")


def move_metrics(work, definition, rows):
    with Projection(definition["families"], definition["datasetIndex"], work) as projection:
        write_move_rows(definition, rows, projection.emit)
        return projection.metrics()


def move_typed_binding(typed, legacy_sha, native_sha):
    return {"legacySHA256": legacy_sha, "nativeSHA256": native_sha, "baselineManifestSHA256": FROZEN_MOVE_MANIFEST,
            "valuesSHA256": hashlib.sha256(encode(typed)).hexdigest()}


def catalog_scope():
    """Describe the database eligible for production and the native artifact qualified here."""
    return {
        "scope": SCOPE, "projectionVersion": 2, "baselineManifestSHA256": FROZEN_MOVE_MANIFEST,
        "productionCatalog": "completeLegacyCoreData",
        "nativeArtifactClassification": "partialReadOnlyNonShipping",
        "exclusions": {"families": ["StoredLocation", "StoredLocationMap", "StoredLocationPokemon", "StoredItem",
                                    "StoredBagItemInfo", "StoredBerryItemInfo"],
                       "deferredRelationships": ["StoredEvolution.item resolves to dataset and exact item name only"]},
    }


def verify(args, work, report):
    baseline = load_baseline(args.baseline_manifest)
    frozen, original, definition = (baseline[n] for n in ("manifest", "original", "definition"))
    moves = load_move_baseline(companion_path(args.baseline_manifest), baseline)
    move_def = moves["definition"]
    move_expected = moves["manifest"]["metrics"]
    previous = report["originalProjection"] = {
        "scope": ",".join(definition["families"]), "projectionVersion": frozen["projectionVersion"],
        "baselineManifestSHA256": FROZEN_MANIFEST, "exclusions": definition["exclusions"],
    }
    expanded = report["moveReference"] = {
        "scope": ",".join(move_def["families"]), "projectionVersion": 2,
        "baselineManifestSHA256": FROZEN_MOVE_MANIFEST, "expected": move_expected, "findings": {},
    }
    ownership = {"inputs": MOVE_INPUTS, "prefixes": MOVE_INPUT_PREFIXES, "retain_entries": True}
    finding_def = {"retainedSchemaV2ScalarFields": set(definition["retainedSchemaV2ScalarFields"]) | FAMILIES.keys()}
    check_reviewed_inputs(args.repository_root, args.crawlers_root, baseline)
    report.update(**catalog_scope(), originalCommit=frozen["originalCommit"], inputIdentitySHA256=frozen["inputIdentitySHA256"],
                  crawlerRevision=frozen["crawlerRevision"])
    legacy_path = no_symlink_components(args.legacy_database)
    reject_store_location(legacy_path)
    repo = args.repository_root.resolve()
    if legacy_path.is_relative_to(repo) and not legacy_path.is_relative_to(repo / "build"):
        raise ValueError("the legacy input must be a generated candidate outside the repository sources and resources")
    identity = artifact(args.legacy_database)
    report["legacy"] = identity.copy()
    # Core Data may create transient shared-memory files even for a read-only store.
    # Give it a byte-identical private copy and recheck both files before publication.
    local = work.parent / "legacy-read.sqlite"
    shutil.copyfile(args.legacy_database, local)
    if artifact(local) != identity:
        raise ValueError("legacy copy differs from the closed input")
    common = [str(args.repository_root), str(args.crawlers_root), str(local), str(work)]
    expected_findings = baseline["findings"]["entries"]

    # A separate process releases the full fifteen-family Core Data snapshot before
    # native generation. The verifier reads the staged JSONL one record at a time.
    run_stage(args.tool, "inspect-legacy-reference", common, work.parent)
    validation = read_json(work / "validation.json")
    preflight = read_json(work / "preflight.json")
    legacy = report["legacy"]
    for key in ("modelFingerprint", "semanticDigest", "rowCounts", "snapshotSchemaVersion"):
        legacy[key] = validation[key]
    previous["findings"] = {"legacy": reconcile(expected_findings, preflight["findings"], validation["issues"], definition)}
    expanded["findings"]["legacy"] = reconcile(
        moves["findings"]["entries"], preflight["findings"], validation["issues"], finding_def, **ownership)
    if not preflight["passed"] or not validation["passed"]:
        raise ValueError("fresh legacy validation or input preflight failed")
    errors = []
    if previous["findings"]["legacy"]["changes"]:
        errors.append("legacy finding multiset differs")
    legacy["expected"] = {k: original[k] for k in ("semanticDigest", "modelFingerprint", "rowCounts", "schemaVersion")}
    if (validation["semanticDigest"] != frozen["semanticDigest"] or validation["modelFingerprint"] != original["modelFingerprint"]
            or validation["rowCounts"] != original["rowCounts"] or validation["snapshotSchemaVersion"] != original["schemaVersion"]):
        errors.append("full legacy semantic digest, physical model or entity coverage differs from the frozen capture")
    if expanded["findings"]["legacy"]["changes"]:
        errors.append("legacy finding multiset differs under expanded ownership")
    legacy_projection = previous["legacy"] = {"projection": project(definition, lambda entity: legacy_rows(work, entity), scratch=work)}
    legacy_projection["differences"] = compare_metrics(legacy_projection["projection"], frozen)
    if legacy_projection["differences"]:
        errors.append("legacy projection differs from frozen records or relationships")

    expanded["legacy"] = {"projection": move_metrics(work, move_def, legacy_move_rows(work))}
    expanded["legacy"]["differences"] = compare_metrics(expanded["legacy"]["projection"], move_expected)
    if expanded["legacy"]["differences"]:
        errors.append("legacy move projection differs from the frozen capture")

    run_stage(args.tool, "generate-native-reference", [*common, frozen["inputIdentitySHA256"]], work.parent)
    native_path = work / "candidate" / CATALOG_NAME
    native = artifact(native_path)
    report["native"] = native
    with closing(sqlite3.connect(native_path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        native["schemaFingerprint"] = hashlib.sha256(native_schema(db, frozen["inputIdentitySHA256"])).hexdigest()
        rows = NativeRows(db, definition, read_json(work / "decimal-strings.json"))
        native_findings = rows.findings()
        previous["findings"]["native"] = reconcile(expected_findings, preflight["findings"], native_findings, definition, scoped=True)
        if previous["findings"]["native"]["changes"]:
            errors.append("native validation findings differ from the frozen scoped multiset")
        native_projection = previous["native"] = {"projection": project(definition, rows.records, scratch=work)}
        native_projection["differences"] = compare_metrics(native_projection["projection"], frozen)
        if native_projection["differences"]:
            errors.append("native projection differs from frozen records or relationships")
        if native_projection["differences"] or legacy_projection["differences"]:
            previous["changedRowsAgainstLegacy"] = record_differences(
                work, definition, rows, native_projection["differences"] + legacy_projection["differences"])
        move_findings = list(native_findings)
        present = {r[0] for r in db.execute("SELECT DISTINCT dataset FROM move")}
        for game in sorted(move_def["datasetIndex"].keys() - present):
            move_findings.append({"code": "missing_dataset", "entity": "StoredMove", "key": game,
                                  "message": "Required generated dataset is absent", "severity": "error"})
        expanded["findings"]["native"] = reconcile(moves["findings"]["entries"], preflight["findings"],
                                                      move_findings, finding_def, scoped=True, **ownership)
        if expanded["findings"]["native"]["changes"]:
            errors.append("native finding multiset differs under expanded ownership")
        expanded["native"] = {"projection": move_metrics(work, move_def, native_move_rows(db, move_def))}
        changes = expanded["native"]["differences"] = compare_metrics(expanded["native"]["projection"], move_expected)
        if changes:
            errors.append("native move projection differs from the frozen capture")
        if changes or expanded["legacy"]["differences"]:
            expanded["changedRowsAgainstLegacy"] = stream_differences(
                work, move_def, changes + expanded["legacy"]["differences"],
                (lambda emit: write_move_rows(move_def, legacy_move_rows(work), emit),
                 lambda emit: write_move_rows(move_def, native_move_rows(db, move_def), emit)),
                "move-legacy-native-differences.jsonl")
    typed_error = work / "typed-error.json"
    if typed_error.exists():
        errors.append(read_json(typed_error)["error"])
    if (work / "typed-reads.json").exists() or not typed_error.exists():
        typed = read_json(work / "typed-reads.json")
        previous["typedReads"] = typed
        verify_typed_fixture(typed, baseline["typedReads"])
        previous["typedReadBinding"] = {"legacySHA256": identity["sha256"], "nativeSHA256": native["sha256"],
                                      "valuesSHA256": hashlib.sha256(encode(typed)).hexdigest()}
    if (work / "move-typed-reads.json").exists() or not typed_error.exists():
        move_typed = expanded["typedReads"] = read_json(work / "move-typed-reads.json")
        verify_typed_fixture(move_typed, moves["typedReads"])
        expanded["typedReadBinding"] = move_typed_binding(move_typed, identity["sha256"], native["sha256"])
    if (artifact(native_path) != {k: native[k] for k in ("sha256", "bytes")} or artifact(args.legacy_database) != identity
            or sha256(local) != identity["sha256"]):
        errors.append("catalog changed during verification")
    if errors:
        raise ValueError(". ".join(errors))
    return native_path


def no_symlink_components(path):
    absolute = path.absolute()
    if any(p.is_symlink() for p in (absolute, *absolute.parents)):
        raise ValueError(f"path has a symbolic-link component: {path}")
    return absolute.resolve()


def reject_store_location(path):
    path = no_symlink_components(path)
    home_library = Path.home().resolve() / "Library"
    protected = ("Application Support", "Containers", "Group Containers", "Developer/CoreSimulator/Devices")
    if (any(path.is_relative_to(home_library / location) for location in protected)
            or any(p.suffix.lower() in (".app", ".appex") for p in (path, *path.parents))
            or path.name.lower().startswith("userdata.sqlite")
            or any(os.path.lexists(parent / "UserData.sqlite") for parent in (path, *path.parents) if parent.is_dir())):
        raise ValueError("reference verification cannot use a production or writable user-store location")


def safe_output(args):
    repo = args.repository_root.resolve()
    output = no_symlink_components(args.output_dir)
    reject_store_location(output)
    if (output == Path.home().resolve() or repo.is_relative_to(output)
            or (output.is_relative_to(repo) and not output.is_relative_to(repo / "build"))):
        raise ValueError("reference verification output must be isolated from repository sources and resources")
    for path in (args.crawlers_root, args.legacy_database.parent, args.baseline_manifest.parent, companion_path(args.baseline_manifest).parent):
        root = path.resolve()
        if output.is_relative_to(root) or root.is_relative_to(output):
            raise ValueError("reference verification output overlaps an input location")
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise ValueError("reference verification requires a new or empty output directory")
    return output


def write_report(path, data):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, sort_keys=True, indent=2)
        stream.write("\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("legacy-database", "baseline-manifest", "output-dir", "repository-root", "crawlers-root", "tool"):
        parser.add_argument("--" + flag, required=True, type=Path)
    args = parser.parse_args(argv)
    errors = (OSError, ValueError, TypeError, KeyError, sqlite3.Error, subprocess.CalledProcessError)
    try:
        output = safe_output(args)
        lock = output / ".verification-in-progress"
        lock.mkdir(mode=0o700)
        if any(p != lock for p in output.iterdir()):
            lock.rmdir()
            raise ValueError("another verifier has already used this output directory")
    except errors as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    report = {"passed": False}
    published = False
    try:
        work = lock / "stages"
        work.mkdir(mode=0o700)
        candidate = verify(args, work, report)
        report["passed"] = True
        write_report(work / "verification.json", report)
        os.link(candidate, output / CATALOG_NAME)
        published = True
        os.link(work / "verification.json", output / "verification.json")
    except errors as exc:
        report.update(passed=False, error=str(exc))
        if published:
            (output / CATALOG_NAME).unlink()
        lock.rename(output / "diagnostics")
        write_report(output / "verification.json", report)
        print(f"error: {exc}", file=sys.stderr)
        return exc.returncode if isinstance(exc, subprocess.CalledProcessError) and exc.returncode > 0 else 5
    shutil.rmtree(lock)
    return 0


if __name__ == "__main__":
    sys.exit(main())
