"""Derive the coexistence projection from the authenticated Issue #71 capture."""

import argparse
import hashlib
import json
import mmap
import re
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPOSITORY_ROOT))

from Scripts.pokemon_reference_projection import (
    COEXISTENCE_FAMILIES,
    COEXISTENCE_INPUTS,
    COEXISTENCE_RELATIONSHIPS,
    COEXISTENCE_SCALAR_FIELDS,
    legacy_rows,
    project_catalog_coexistence,
)

ORIGINAL_MANIFEST_SHA256 = "002118130004fffcadf3ba0a79295b089066fc2c64c654565a32183723bd72eb"
ORIGINAL_PROJECTION_SHA256 = "5132256cccf4b12070ace8a8c263946b9bf71781bbe258cb283c3987f0c28008"
PREVIOUS_PROJECTION_SHA256 = "6ed53534a04fdc8584c98b5069e88aad281b2d1dddcae537a222265083aae322"
KINDS = ("records", "relationships")


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def verified_json(path, expected, label):
    if path.is_symlink() or digest(path) != expected:
        raise ValueError(f"Authenticated {label} changed: {path}")
    return json.loads(path.read_bytes())


def save(path, value):
    with path.open("xb") as output:
        output.write(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2).encode() + b"\n")


def capture_records(data, start, count):
    for index in range(count):
        if index + 1 == count:
            end = data.find(b']},{"name":"Stored', start)
            if end < 0:
                end = data.find(b']}],"modelFingerprint"', start)
            if end < 0:
                raise ValueError("Missing captured entity boundary")
        else:
            boundary = data.find(b'},{"attributes":[', start)
            if boundary < 0:
                raise ValueError("Missing captured record boundary")
            end = boundary + 1
        yield json.loads(data[start:end])
        start = end + 1


def derive(args):
    root = REPOSITORY_ROOT
    issue71 = root / "Scripts/DataPipeline/PokemonReferenceBaseline"
    original_projection = verified_json(
        issue71 / "projection-manifest.json", ORIGINAL_PROJECTION_SHA256, "Issue #71 projection manifest"
    )
    original = verified_json(args.capture / "manifest.json", ORIGINAL_MANIFEST_SHA256, "Issue #71 capture manifest")
    if original_projection["baselineManifestSHA256"] != ORIGINAL_MANIFEST_SHA256:
        raise ValueError("Issue #71 projection manifest refers to a different capture")
    if original_projection["semanticDigest"] != original["semanticDigest"]:
        raise ValueError("Issue #71 projections refer to different frozen snapshots")

    previous_path = root / "Scripts/DataPipeline/MoveReferenceBaseline/projection-manifest.json"
    previous = verified_json(previous_path, PREVIOUS_PROJECTION_SHA256, "Issue #72 projection manifest")
    if previous["baselineManifestSHA256"] != ORIGINAL_MANIFEST_SHA256:
        raise ValueError("Issue #72 projection manifest refers to a different capture")
    if any(previous[key] != original_projection[key] for key in
           ("crawlerRevision", "inputIdentitySHA256", "originalCommit", "semanticDigest")):
        raise ValueError("Issue #72 projection provenance differs from Issue #71")

    original_artifacts = original_projection["artifactSHA256"]
    definition_source = verified_json(
        issue71 / "projection-definition.json", original_artifacts["projection-definition.json"],
        "Issue #71 projection definition",
    )
    findings_source = verified_json(
        issue71 / "finding-multisets.json", original_artifacts["finding-multisets.json"],
        "Issue #71 finding multisets",
    )
    snapshot = args.capture / "canonical-snapshot.json"
    if snapshot.is_symlink() or digest(snapshot) != original["semanticDigest"]:
        raise ValueError("Issue #71 canonical snapshot failed authentication")

    definition = {
        "version": 1,
        "families": list(COEXISTENCE_FAMILIES),
        "datasetIndex": definition_source["datasetIndex"],
        "semanticScalarFields": COEXISTENCE_SCALAR_FIELDS,
        "relationshipFields": {key: sorted(value) for key, value in COEXISTENCE_RELATIONSHIPS.items()},
        "inputPaths": sorted(COEXISTENCE_INPUTS),
        "encoding": "Sorted compact UTF-8 JSON projection buckets with explicit records and named relationship key arrays.",
    }

    with tempfile.TemporaryDirectory(dir=args.scratch, prefix="catalog-coexistence-") as temporary:
        work = Path(temporary)
        with snapshot.open("rb") as source, mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ) as data:
            headers = {match[1].decode(): match.end() for match in re.finditer(rb'\{"name":"(Stored\w+)","records":\[', data)}
            if set(headers) != set(original["rowCounts"]):
                raise ValueError("Issue #71 entity inventory differs from its capture manifest")
            for entity in COEXISTENCE_SCALAR_FIELDS:
                path = work / f"{entity}.jsonl"
                with path.open("xb") as output:
                    for row in capture_records(data, headers[entity], original["rowCounts"][entity]):
                        output.write(json.dumps({
                            "key": row["key"], "attributes": row["attributes"], "relationships": row["relationships"],
                        }, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode() + b"\n")
        metrics = project_catalog_coexistence(
            definition, lambda entity: legacy_rows(work, entity), scratch=work
        )

    entries = []
    for entry in findings_source["entries"]:
        result = dict(entry)
        if result["phase"] == "preflight":
            projected = result["key"] in COEXISTENCE_INPUTS
        else:
            projected = result["entity"] in COEXISTENCE_SCALAR_FIELDS
        result["scope"] = "projected" if projected else "outsideProjection"
        entries.append(result)

    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise ValueError(f"Companion output directory must be empty: {output}")
    save(output / "projection-definition.json", definition)
    save(output / "finding-multisets.json", {"entries": entries})
    artifacts = {
        name: digest(output / name)
        for name in ("projection-definition.json", "finding-multisets.json")
    }
    artifacts["derive.py"] = digest(Path(__file__))
    manifest = {
        "artifactSHA256": artifacts,
        "baselineManifestSHA256": ORIGINAL_MANIFEST_SHA256,
        "crawlerRevision": original_projection["crawlerRevision"],
        "inputIdentitySHA256": original_projection["inputIdentitySHA256"],
        "metrics": metrics,
        "originalCommit": original["sourceCommit"],
        "previousProjectionSHA256": PREVIOUS_PROJECTION_SHA256,
        "projectionVersion": 1,
        "semanticDigest": original["semanticDigest"],
        "sourceProjectionManifestSHA256": ORIGINAL_PROJECTION_SHA256,
    }
    save(output / "projection-manifest.json", manifest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    derive(parser.parse_args())
