"""Verify catalog formats against frozen projections, findings, and typed queries."""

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
    COEXISTENCE_FAMILIES, COEXISTENCE_INPUTS, COEXISTENCE_RELATIONSHIPS, COEXISTENCE_SCALAR_FIELDS,
    Projection, encode, finding_changes, finding_entries, legacy_rows, project, project_catalog_coexistence,
    write_catalog_coexistence_rows, write_pokemon_rows,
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
FROZEN_CATALOG_COEXISTENCE_MANIFEST = "ecefc774ec926ed048dd9422679035c94b7530b0a0154b6521b88cc4ed14e813"
COEXISTENCE_TYPED_READBACK_FIELDS = frozenset({
    "game", "locations", "mapLocation", "maps", "encounterLocation", "encountersAtLocation",
    "encountersForPokemonName", "encountersForPokemon", "items", "bagItem", "bagDetails",
    "bagDetailsForBerryItem", "berryItem", "berryDetails", "berryDetailsForBagItem",
})
METRIC_LEVELS = ("total", "byFamily", "byDataset", "byFamilyAndDataset")
PAIR_FILE_NAME = "CatalogPair.json"
PAIR_VALIDATION_FILE_NAME = "pair-validation.json"
LEGACY_FILE_NAME = "Pokedex.sqlite"
NATIVE_SCHEMA_VERSION = 3


def companion_path(previous):
    return previous.parent.parent / "MoveReferenceBaseline" / "projection-manifest.json"


def coexistence_companion_path(previous):
    return previous.parent.parent / "CatalogCoexistenceBaseline" / "projection-manifest.json"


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


def load_coexistence_baseline(path, previous, moves):
    """Authenticate the six-family companion and its Issue #71/#72 provenance chain."""
    doc = json.loads(checked(path, FROZEN_CATALOG_COEXISTENCE_MANIFEST, "frozen coexistence projection manifest"))
    names = {"derive.py", "projection-definition.json", "finding-multisets.json"}
    if set(doc["artifactSHA256"]) != names:
        raise ValueError("incomplete frozen coexistence artifact inventory")
    artifacts = {name: checked(path.with_name(name), checksum, "frozen coexistence " + name)
                 for name, checksum in doc["artifactSHA256"].items()}
    definition = json.loads(artifacts["projection-definition.json"])
    if (doc["projectionVersion"] != 1 or definition["version"] != 1
            or doc["baselineManifestSHA256"] != previous["manifest"]["baselineManifestSHA256"]
            or doc["sourceProjectionManifestSHA256"] != FROZEN_MANIFEST
            or doc["previousProjectionSHA256"] != FROZEN_MOVE_MANIFEST
            or definition["datasetIndex"] != previous["definition"]["datasetIndex"]
            or definition["families"] != list(COEXISTENCE_FAMILIES)
            or definition["semanticScalarFields"] != COEXISTENCE_SCALAR_FIELDS
            or definition["relationshipFields"] != {key: sorted(value) for key, value in COEXISTENCE_RELATIONSHIPS.items()}
            or definition["inputPaths"] != sorted(COEXISTENCE_INPUTS)
            or any(doc[key] != previous["manifest"][key] for key in
                   ("baselineManifestSHA256", "crawlerRevision", "inputIdentitySHA256", "originalCommit", "semanticDigest"))
            or any(doc[key] != moves["manifest"][key] for key in
                   ("baselineManifestSHA256", "crawlerRevision", "inputIdentitySHA256", "originalCommit", "semanticDigest"))):
        raise ValueError("inconsistent frozen coexistence projection provenance")
    return {"manifest": doc, "definition": definition,
            "findings": json.loads(artifacts["finding-multisets.json"])}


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


def legacy_generation_id(path):
    """Read the closed store's UUID through Core Data without writing to it."""
    script = '''\
ObjC.import("CoreData")
function run(argv) {
    const url = $.NSURL.fileURLWithPath($(argv[0]))
    const options = $.NSMutableDictionary.alloc.init
    options.setObjectForKey($(true), $.NSReadOnlyPersistentStoreOption)
    const metadata = $.NSPersistentStoreCoordinator.metadataForPersistentStoreOfTypeURLOptionsError(
        $.NSSQLiteStoreType, url, options, Ref()
    )
    if (!metadata || metadata.isNil()) throw Error("Cannot read Core Data store metadata")
    const storeUUID = ObjC.unwrap(metadata.objectForKey($.NSStoreUUIDKey))
    if (!storeUUID) throw Error("Core Data store metadata has no UUID")
    return storeUUID
}
'''
    command = ["/usr/bin/osascript", "-l", "JavaScript", "-", str(path.resolve())]
    try:
        result = subprocess.run(command, input=script, capture_output=True, text=True, check=True)
    except subprocess.CalledProcessError as error:
        detail = (error.stderr or "").strip()
        message = "cannot read Core Data store UUID"
        if detail:
            message += f": {detail}"
        raise ValueError(message) from error
    generation_id = result.stdout.strip()
    if not generation_id:
        raise ValueError("Core Data store metadata has no NSStoreUUID generation ID")
    return generation_id


def catalog_pair_manifest(legacy_path, native_path, generation_id, input_identity, native_sha256=None):
    """Describe the two exact closed files selected from one reviewed generation."""
    if legacy_path.name != LEGACY_FILE_NAME:
        raise ValueError(f"paired legacy candidate must be named {LEGACY_FILE_NAME}")
    if not generation_id or not input_identity:
        raise ValueError("catalog pair identities must be nonempty")
    legacy = artifact(legacy_path)
    native = artifact(native_path)
    if native_sha256 is not None and native["sha256"] != native_sha256:
        raise ValueError("native catalog changed before pair descriptor creation")
    return {
        "format": "PokedexCatalogPair",
        "schemaVersion": 1,
        "generationID": generation_id,
        "inputIdentity": input_identity,
        "artifacts": {
            "legacy": {
                "fileName": LEGACY_FILE_NAME,
                "format": "CoreData",
                "sha256": legacy["sha256"],
                "bytes": legacy["bytes"],
                "generationID": generation_id,
            },
            "native": {
                "fileName": CATALOG_NAME,
                "format": "PokemonReference",
                "schemaVersion": NATIVE_SCHEMA_VERSION,
                "scope": SCOPE,
                "sha256": native["sha256"],
                "bytes": native["bytes"],
                "generationID": generation_id,
            },
        },
    }


def pair_validation_inputs(report):
    """Select the three projection scopes for each side of the exact catalog pair."""
    scopes = {
        "pokemonReference": report["originalProjection"],
        "moveReference": report["moveReference"],
        "catalogCoexistence": report["catalogCoexistence"],
    }
    result = {side: {} for side in ("legacy", "native")}
    for side in result:
        for name, section in scopes.items():
            result[side][name] = {
                "projection": section[side]["projection"],
                "differences": section[side]["differences"],
                "findings": section["findings"][side],
            }
    return result


def pair_validation_record(report, pair_descriptor_bytes, semantic_report_bytes):
    """Hash canonical validation sections and the exact published report bytes."""
    sections = report["pairValidationInputs"]
    catalog_pair = report["catalogPair"]
    if set(sections) != {"legacy", "native"}:
        raise ValueError("pair validation requires separate legacy and native sections")
    if (set(catalog_pair) != {"generationID", "inputIdentity", "descriptorSha256"}
            or report.get("passed") is not True
            or not isinstance(catalog_pair.get("generationID"), str) or not catalog_pair["generationID"]
            or not isinstance(catalog_pair.get("inputIdentity"), str) or not catalog_pair["inputIdentity"]
            or catalog_pair["descriptorSha256"] != hashlib.sha256(pair_descriptor_bytes).hexdigest()):
        raise ValueError("pair validation does not bind the passing catalog descriptor")
    return {
        "schemaVersion": 1,
        "status": "passed",
        "generationID": catalog_pair["generationID"],
        "inputIdentity": catalog_pair["inputIdentity"],
        "pairDescriptorSha256": hashlib.sha256(pair_descriptor_bytes).hexdigest(),
        "semanticReportSha256": hashlib.sha256(semantic_report_bytes).hexdigest(),
        "legacyValidationSha256": hashlib.sha256(encode(sections["legacy"])).hexdigest(),
        "nativeValidationSha256": hashlib.sha256(encode(sections["native"])).hexdigest(),
    }


def write_canonical_json(path, value):
    with path.open("xb") as stream:
        stream.write(encode(value))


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


def record_coexistence_differences(work, definition, rows, changes):
    def legacy(emit):
        write_catalog_coexistence_rows(definition, lambda entity: legacy_rows(work, entity), emit)
    def native(emit):
        write_catalog_coexistence_rows(definition, rows.records, emit)
    return stream_differences(work, definition, changes, (legacy, native),
                              "legacy-native-coexistence-differences.jsonl")


def move_metrics(work, definition, rows):
    with Projection(definition["families"], definition["datasetIndex"], work) as projection:
        write_move_rows(definition, rows, projection.emit)
        return projection.metrics()


def move_typed_binding(typed, legacy_sha, native_sha):
    return {"legacySHA256": legacy_sha, "nativeSHA256": native_sha, "baselineManifestSHA256": FROZEN_MOVE_MANIFEST,
            "valuesSHA256": hashlib.sha256(encode(typed)).hexdigest()}


def coexistence_typed_readback_record(work, typed_error, legacy_sha, native_sha):
    """Read and bind typed rows from the native catalog coexistence checks."""
    path = Path(work) / "coexistence-typed-reads.json"
    if not path.exists():
        if Path(typed_error).exists():
            return None
        raise ValueError("native typed qualification omitted coexistence-typed-reads.json")
    readback = read_json(path)
    if not isinstance(readback, dict):
        raise ValueError("coexistence typed readback must be a JSON object")
    if set(readback) != COEXISTENCE_TYPED_READBACK_FIELDS:
        raise ValueError("coexistence typed readback has missing or unexpected fields")
    return {
        "typedReads": readback,
        "typedReadBinding": {
            "legacySHA256": legacy_sha,
            "nativeSHA256": native_sha,
            "valuesSHA256": hashlib.sha256(encode(readback)).hexdigest(),
        },
    }


def catalog_scope():
    """Describe the complete native catalog alongside the current Core Data consumer."""
    return {
        "scope": SCOPE, "projectionVersion": 1, "baselineManifestSHA256": FROZEN_CATALOG_COEXISTENCE_MANIFEST,
        "productionCatalog": "completeLegacyCoreData",
        "nativeArtifactClassification": "completeReadOnlyCoexistence",
        "exclusions": {"families": [], "deferredRelationships": []},
    }


def catalog_coexistence_scope(baseline):
    return {
        "scope": ",".join(COEXISTENCE_FAMILIES),
        "projectionVersion": baseline["manifest"]["projectionVersion"],
        "baselineManifestSHA256": FROZEN_CATALOG_COEXISTENCE_MANIFEST,
        "expected": baseline["manifest"]["metrics"],
        "legacy": {},
        "native": {},
        "findings": {},
    }


def verify(args, work, report):
    baseline = load_baseline(args.baseline_manifest)
    frozen, original, definition = (baseline[n] for n in ("manifest", "original", "definition"))
    moves = load_move_baseline(companion_path(args.baseline_manifest), baseline)
    coexistence = load_coexistence_baseline(coexistence_companion_path(args.baseline_manifest), baseline, moves)
    move_def = moves["definition"]
    move_expected = moves["manifest"]["metrics"]
    coexistence_def = coexistence["definition"]
    coexistence_expected = coexistence["manifest"]["metrics"]
    previous = report["originalProjection"] = {
        "scope": ",".join(definition["families"]), "projectionVersion": frozen["projectionVersion"],
        "baselineManifestSHA256": FROZEN_MANIFEST, "exclusions": definition["exclusions"],
    }
    expanded = report["moveReference"] = {
        "scope": ",".join(move_def["families"]), "projectionVersion": 2,
        "baselineManifestSHA256": FROZEN_MOVE_MANIFEST, "expected": move_expected, "findings": {},
    }
    catalog = report["catalogCoexistence"] = catalog_coexistence_scope(coexistence)
    ownership = {"inputs": MOVE_INPUTS, "prefixes": MOVE_INPUT_PREFIXES, "retain_entries": True}
    coexistence_ownership = {"inputs": COEXISTENCE_INPUTS, "prefixes": (), "retain_entries": True}
    finding_def = {"retainedSchemaV2ScalarFields": set(definition["retainedSchemaV2ScalarFields"]) | FAMILIES.keys()}
    check_reviewed_inputs(args.repository_root, args.crawlers_root, baseline)
    report.update(**catalog_scope(), originalCommit=frozen["originalCommit"], inputIdentitySHA256=frozen["inputIdentitySHA256"],
                  crawlerRevision=frozen["crawlerRevision"])
    legacy_path = no_symlink_components(args.legacy_database)
    reject_store_location(legacy_path)
    if legacy_path.name != LEGACY_FILE_NAME:
        raise ValueError(f"paired legacy candidate must be named {LEGACY_FILE_NAME}")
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
    generation_id = legacy_generation_id(local)
    common = [str(args.repository_root), str(args.crawlers_root), str(local), str(work)]
    report["legacy"]["generationID"] = generation_id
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
    catalog["findings"]["legacy"] = reconcile(
        coexistence["findings"]["entries"], preflight["findings"], validation["issues"],
        coexistence_def, scoped=True, **coexistence_ownership)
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

    catalog["legacy"] = {
        "projection": project_catalog_coexistence(
            coexistence_def, lambda entity: legacy_rows(work, entity), scratch=work
        )
    }
    catalog["legacy"]["differences"] = compare_metrics(catalog["legacy"]["projection"], coexistence_expected)
    if catalog["findings"]["legacy"]["changes"]:
        errors.append("legacy coexistence finding multiset differs from the frozen capture")
    if catalog["legacy"]["differences"]:
        errors.append("legacy coexistence projection differs from the frozen capture")

    native_source = getattr(args, "native_database", None)
    native_source_identity = None
    if native_source is None:
        run_stage(args.tool, "generate-native-reference", [*common, frozen["inputIdentitySHA256"], generation_id], work.parent)
        native_path = work / "candidate" / CATALOG_NAME
    else:
        native_source = no_symlink_components(native_source)
        reject_store_location(native_source)
        information = native_source.lstat()
        if (native_source.name != CATALOG_NAME or not native_source.is_file() or information.st_size <= 0
                or information.st_nlink != 1 or information.st_uid != os.getuid() or information.st_mode & 0o022
                or any(os.path.lexists(str(native_source) + suffix) for suffix in ("-wal", "-shm", "-journal"))):
            raise ValueError("cached native catalog is missing, unsafe, or has SQLite sidecars")
        if native_source.is_relative_to(repo) and not native_source.is_relative_to(repo / "build"):
            raise ValueError("the cached native catalog must be an isolated build artifact")
        native_source_identity = artifact(native_source)
        native_path = work / "candidate" / CATALOG_NAME
        native_path.parent.mkdir(mode=0o700)
        shutil.copyfile(native_source, native_path)
        if artifact(native_path) != native_source_identity:
            raise ValueError("cached native catalog changed while creating the verification copy")
        run_stage(
            args.tool,
            "verify-native-reference",
            [*common, frozen["inputIdentitySHA256"], str(native_path)],
            work.parent,
        )
    native = artifact(native_path)
    report["native"] = native
    with closing(sqlite3.connect(native_path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        native["schemaFingerprint"] = hashlib.sha256(
            native_schema(db, frozen["inputIdentitySHA256"], generation_id)
        ).hexdigest()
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
        catalog["findings"]["native"] = reconcile(
            coexistence["findings"]["entries"], preflight["findings"], native_findings,
            coexistence_def, scoped=True, **coexistence_ownership)
        if catalog["findings"]["native"]["changes"]:
            errors.append("native coexistence finding multiset differs from the frozen capture")
        catalog["native"] = {
            "projection": project_catalog_coexistence(coexistence_def, rows.records, scratch=work)
        }
        catalog["native"]["differences"] = compare_metrics(catalog["native"]["projection"], coexistence_expected)
        if catalog["native"]["differences"]:
            errors.append("native coexistence projection differs from the frozen capture")
        if catalog["native"]["differences"] or catalog["legacy"]["differences"]:
            record_coexistence_differences(
                work, coexistence_def, rows, catalog["native"]["differences"] + catalog["legacy"]["differences"]
            )
    typed_error = work / "typed-error.json"
    if typed_error.exists():
        errors.append(read_json(typed_error)["error"])
    coexistence_typed = coexistence_typed_readback_record(
        work, typed_error, identity["sha256"], native["sha256"]
    )
    if coexistence_typed is not None:
        catalog.update(coexistence_typed)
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
    if (artifact(native_path) != {k: native[k] for k in ("sha256", "bytes")}
            or (native_source is not None and artifact(native_source) != native_source_identity)
            or artifact(args.legacy_database) != identity or sha256(local) != identity["sha256"]):
        errors.append("catalog changed during verification")
    if errors:
        raise ValueError(". ".join(errors))
    report["pairValidationInputs"] = pair_validation_inputs(report)
    pair = catalog_pair_manifest(args.legacy_database, native_path, generation_id,
                                 frozen["inputIdentitySHA256"], native["sha256"])
    pair_path = work / PAIR_FILE_NAME
    write_canonical_json(pair_path, pair)
    report["catalogPair"] = {
        "generationID": generation_id,
        "inputIdentity": frozen["inputIdentitySHA256"],
        "descriptorSha256": sha256(pair_path),
    }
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
    input_roots = [args.crawlers_root, args.legacy_database.parent, args.baseline_manifest.parent,
                   companion_path(args.baseline_manifest).parent,
                   coexistence_companion_path(args.baseline_manifest).parent]
    native_database = getattr(args, "native_database", None)
    if native_database is not None:
        input_roots.append(native_database.parent)
    for path in input_roots:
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
    parser.add_argument("--native-database", type=Path)
    args = parser.parse_args(argv)
    errors = (OSError, ValueError, TypeError, KeyError, sqlite3.Error,
              subprocess.CalledProcessError)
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
    published = []
    try:
        work = lock / "stages"
        work.mkdir(mode=0o700)
        candidate = verify(args, work, report)
        report["passed"] = True
        report_path = work / "verification.json"
        write_report(report_path, report)
        descriptor_path = work / PAIR_FILE_NAME
        descriptor_bytes = descriptor_path.read_bytes()
        report_bytes = report_path.read_bytes()
        validation = pair_validation_record(report, descriptor_bytes, report_bytes)
        write_report(work / PAIR_VALIDATION_FILE_NAME, validation)
        artifacts = (
            (candidate, CATALOG_NAME),
            (report_path, "verification.json"),
            (descriptor_path, PAIR_FILE_NAME),
            (work / PAIR_VALIDATION_FILE_NAME, PAIR_VALIDATION_FILE_NAME),
        )
        for source, name in artifacts:
            os.link(source, output / name)
            published.append(name)
    except errors as exc:
        report.update(passed=False, error=str(exc))
        for name in published:
            (output / name).unlink()
        lock.rename(output / "diagnostics")
        write_report(output / "verification.json", report)
        print(f"error: {exc}", file=sys.stderr)
        return exc.returncode if isinstance(exc, subprocess.CalledProcessError) and exc.returncode > 0 else 5
    shutil.rmtree(lock)
    return 0


if __name__ == "__main__":
    sys.exit(main())
