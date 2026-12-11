"""Qualify a closed partial Pokémon catalog against the independent legacy capture."""

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Scripts.pokemon_reference_native import NativeRows, native_schema
from Scripts.pokemon_reference_projection import encode, finding_changes, finding_entries, legacy_rows, project

# Recorded before the generator or its dependencies changed. The input manifest pins
# every reviewed export and the legacy model, including the eleven external inputs.
FROZEN_MANIFEST = "5132256cccf4b12070ace8a8c263946b9bf71781bbe258cb283c3987f0c28008"
FROZEN_PIPELINE_MANIFEST = "994c2e9b6bcf567e7233fc6a3cb0d1796e60325fb113ec5fe754afa7839ae1ec"
FROZEN_CRAWLER_SOURCE = "439df1b899496f77ecb80ad4a990a09deedd1f4e835abac2e1de2cf0bcefa916"
CATALOG_NAME = "PokemonReference.sqlite"
SCOPE = "dataset,pokemon,formsAndStats,pokedexNumbers,abilities"


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_json(path):
    return json.loads(path.read_bytes())


def checked(path, expected, label):
    if path.is_symlink() or not path.is_file() or sha256(path) != expected:
        raise ValueError(f"{label} checksum mismatch: {path.name}")


def load_baseline(path):
    checked(path, FROZEN_MANIFEST, "frozen projection manifest")
    doc = read_json(path)
    names = {"project.py", "projection-definition.json", "finding-multisets.json", "scarlet-doduo.json"}
    if set(doc["artifactSHA256"]) != names:
        raise ValueError("incomplete frozen artifact inventory")
    for name, checksum in doc["artifactSHA256"].items():
        checked(path.with_name(name), checksum, "frozen " + name)
    checked(path.with_name("manifest.json"), doc["baselineManifestSHA256"], "original capture manifest")
    original = read_json(path.with_name("manifest.json"))
    if (original["semanticDigest"] != doc["semanticDigest"] or original["sourceCommit"] != doc["originalCommit"]
            or original["provenanceSha256"]["original-inputs-and-tools.json"] != doc["inputIdentitySHA256"]):
        raise ValueError("inconsistent frozen source or input provenance")
    return {"manifest": doc, "original": original, "definition": read_json(path.with_name("projection-definition.json")),
            "findings": read_json(path.with_name("finding-multisets.json")), "doduo": read_json(path.with_name("scarlet-doduo.json"))}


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

    for level in ("total", "byFamily", "byDataset", "byFamilyAndDataset"):
        compare(frozen[level], actual[level], [level])
    return changes


def reconcile(expected, preflight, database, definition, scoped=False):
    observed = finding_entries(preflight, database, definition)
    if scoped:
        expected = [e for e in expected if e["scope"] == "projected"]
        observed = [e for e in observed if e["scope"] == "projected"]
    return {"scope": "projected" if scoped else "fullLegacy",
            "expectedOccurrences": sum(e["occurrences"] for e in expected),
            "observedOccurrences": sum(e["occurrences"] for e in observed),
            "changes": finding_changes(expected, observed)}


def verify_typed_fixture(typed, frozen):
    """Bind the materialized Swift reads to the independently captured Doduo record."""
    expected_keys = {"doduo", "rotom", "neutralizingGas", "doduoForms", "scarletRoleMembers", "swordForecast"}
    if set(typed) != expected_keys:
        raise ValueError("incomplete typed reference read report")
    row, = typed["doduo"]
    form, = typed["doduoForms"]
    if [row["game"], row["speciesIndex"], form["ordinal"], form["name"]] != frozen["identity"]:
        raise ValueError("typed Doduo identity differs from reviewed fixture")
    numbers = {k: v for k, v in frozen["generated"]["dex"].items() if v != -1}
    roles = {k: frozen["generated"][k][0] for k in ("primary", "secondary", "hidden")}
    if row["name"] != "Doduo" or row["numbers"] != numbers or form["slots"] != roles:
        raise ValueError("typed Doduo dex numbers or ability slots differ from reviewed fixture")
    if (not typed["rotom"] or not typed["neutralizingGas"] or typed["swordForecast"] != []
            or set(typed["scarletRoleMembers"]) != set(roles)):
        raise ValueError("missing typed form or reverse-membership results")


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


def record_differences(work, definition, rows, changes):
    """Compare the changed native buckets to the independently read legacy rows."""
    buckets = {tuple(c["scope"][1:]) for c in changes if c["scope"][0] == "byFamilyAndDataset"}
    def bucket_values(reader):
        result = {}
        def collect(family, game, kind, key, value):
            if (family, game, kind) in buckets:
                result[encode([family, game, kind, key])] = value
        project(definition, reader, observe=collect)
        return result
    legacy = bucket_values(lambda entity: legacy_rows(work, entity))
    native = bucket_values(rows.records)
    count = 0
    with (work / "legacy-native-differences.jsonl").open("xb") as output:
        for key in sorted(legacy.keys() | native.keys()):
            change = {}
            if key in legacy:
                change["legacy"] = legacy[key]
            if key in native:
                change["native"] = native[key]
            if len(change) == 1 or change["legacy"] != change["native"]:
                output.write(encode(dict(change, identity=json.loads(key))) + b"\n")
                count += 1
    return count


def verify(args, work, report):
    baseline = load_baseline(args.baseline_manifest)
    frozen, original, definition = (baseline[n] for n in ("manifest", "original", "definition"))
    check_reviewed_inputs(args.repository_root, args.crawlers_root, baseline)
    report.update(scope=SCOPE, projectionVersion=definition["version"], originalCommit=frozen["originalCommit"],
                  baselineManifestSHA256=FROZEN_MANIFEST, inputIdentitySHA256=frozen["inputIdentitySHA256"],
                  crawlerRevision=frozen["crawlerRevision"], exclusions=definition["exclusions"])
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
    # native generation. Only the five scoped record streams cross this boundary.
    run_stage(args.tool, "inspect-legacy-reference", common, work.parent)
    validation = read_json(work / "validation.json")
    preflight = read_json(work / "preflight.json")
    legacy = report["legacy"]
    for key in ("modelFingerprint", "semanticDigest", "rowCounts", "snapshotSchemaVersion"):
        legacy[key] = validation[key]
    report["findings"] = {"legacy": reconcile(expected_findings, preflight["findings"], validation["issues"], definition)}
    if not preflight["passed"] or not validation["passed"]:
        raise ValueError("fresh legacy validation or input preflight failed")
    errors = []
    if report["findings"]["legacy"]["changes"]:
        errors.append("legacy finding multiset differs")
    legacy["expected"] = {k: original[k] for k in ("semanticDigest", "modelFingerprint", "rowCounts", "schemaVersion")}
    if (validation["semanticDigest"] != frozen["semanticDigest"] or validation["modelFingerprint"] != original["modelFingerprint"]
            or validation["rowCounts"] != original["rowCounts"] or validation["snapshotSchemaVersion"] != original["schemaVersion"]):
        errors.append("full legacy semantic digest, physical model or entity coverage differs from the frozen capture")
    legacy["projection"] = project(definition, lambda entity: legacy_rows(work, entity))
    legacy["differences"] = compare_metrics(legacy["projection"], frozen)
    if legacy["differences"]:
        errors.append("legacy projection differs from frozen records or relationships")

    run_stage(args.tool, "generate-native-reference", [*common, frozen["inputIdentitySHA256"]], work.parent)
    native_path = work / "candidate" / CATALOG_NAME
    native = artifact(native_path)
    report["native"] = native
    with closing(sqlite3.connect(native_path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        native["schemaFingerprint"] = hashlib.sha256(native_schema(db, frozen["inputIdentitySHA256"])).hexdigest()
        rows = NativeRows(db, definition, read_json(work / "decimal-strings.json"))
        report["findings"]["native"] = reconcile(expected_findings, preflight["findings"], rows.findings(), definition, scoped=True)
        if report["findings"]["native"]["changes"]:
            errors.append("native validation findings differ from the frozen scoped multiset")
        native["projection"] = project(definition, rows.records)
        native["differences"] = compare_metrics(native["projection"], frozen)
        if native["differences"]:
            errors.append("native projection differs from frozen records or relationships")
            native["changedRowsAgainstLegacy"] = record_differences(work, definition, rows, native["differences"])
    if (work / "typed-error.json").exists():
        errors.append(read_json(work / "typed-error.json")["error"])
    else:
        typed = read_json(work / "typed-reads.json")
        report["typedReads"] = typed
        verify_typed_fixture(typed, baseline["doduo"])
        report["typedReadBinding"] = {"legacySHA256": identity["sha256"], "nativeSHA256": native["sha256"],
                                      "valuesSHA256": hashlib.sha256(encode(typed)).hexdigest()}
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
    for path in (args.crawlers_root, args.legacy_database.parent, args.baseline_manifest.parent):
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
