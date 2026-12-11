"""Derive compact move-catalog expectations solely from the authenticated original capture.

Run on the Mac that holds the retained snapshot. The normal verifier consumes the
resulting manifest and fixtures and never executes this program. Intermediate sorted
streams live in a private temporary directory outside the original evidence.
"""

import argparse
import base64
import hashlib
import json
import mmap
import os
import re
import subprocess
import tempfile
from contextlib import ExitStack
from pathlib import Path

ORIGINAL_MANIFEST = "002118130004fffcadf3ba0a79295b089066fc2c64c654565a32183723bd72eb"
PREVIOUS_PROJECTION = "5132256cccf4b12070ace8a8c263946b9bf71781bbe258cb283c3987f0c28008"
FAMILIES = {
    "StoredMove": "moves",
    "StoredMachine": "machines",
    "StoredLearnsetEntry": "learnsets",
    "StoredEvolution": "evolutions",
}
KEY_FIELDS = {
    "StoredMove": ["z_game", "z_index", "z_name"],
    "StoredMachine": ["z_game", "z_type", "z_number"],
    "StoredLearnsetEntry": ["z_game", "z_learnsetType", "z_level", "@z_form", "@z_move", "@z_machine", "@z_fathers"],
    "StoredEvolution": ["z_game", "z_familyName", "@z_from", "@z_to", "z_methodName", "z_methodData",
                        "z_conditionName", "z_conditionData", "z_conditionName2", "z_conditionData2"],
    "StoredPokemonForm": ["z_game", "z_index", "z_formIndex", "z_name"],
}
EXTRA_INPUTS = {
    "Crawlers/Data/Moves.json", "Crawlers/Data/MoveDescriptions.json",
    "Crawlers/Data/LearnsetLevel3.json", "Crawlers/Data/LearnsetMachines3.json",
    "Crawlers/Data/LearnsetBreeding.json", "Crawlers/Data/LearnsetTutoring3.json",
    "Crawlers/Data/BulbapediaItems.json", "Crawlers/Data/PokemonDBItems.json",
    "Research/Evolutions.tsv", "Research/MoveExternalLinks.tsv",
    "Research/MoveFormNameMappings.tsv", "Research/TRs.tsv",
}
KINDS = ("records", "relationships")


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def authenticated(path, expected):
    if path.is_symlink() or digest(path) != expected:
        raise ValueError(f"Independent evidence changed: {path}")
    return json.loads(path.read_bytes())


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def save(path, value):
    with path.open("x", encoding="utf-8") as output:
        json.dump(value, output, indent=2, ensure_ascii=False, sort_keys=True)
        output.write("\n")


def records(data, start, count):
    """The capture encoder writes each record with attributes as its first field."""
    for index in range(count):
        if index + 1 == count:
            # The last relationship array can be empty or populated. Find the end
            # of the entity, independently of its final relationship's shape.
            boundary = data.find(b']},{"name":"Stored', start)
            if boundary < 0:
                boundary = data.find(b']}],"modelFingerprint"', start)
            if boundary < 0:
                raise ValueError("Missing captured entity boundary")
            end = boundary
        else:
            boundary = data.find(b'},{"attributes":[', start)
            if boundary < 0:
                raise ValueError("Missing captured record boundary")
            end = boundary + 1
        yield json.loads(data[start:end])
        start = end + 1


def key_for(entity, fields, edges):
    values = [",".join(edges[name[1:]]) if name.startswith("@") else fields[name]
              for name in KEY_FIELDS[entity]]
    return entity + ":" + ".".join(base64.b64encode(value.encode()).decode() for value in values)


def collect(capture, original, definition, handles):
    snapshot = capture / "canonical-snapshot.json"
    if digest(snapshot) != original["semanticDigest"]:
        raise ValueError("Full independent snapshot failed authentication")
    with snapshot.open("rb") as source, mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ) as data:
        headers = {m[1].decode(): m.end() for m in re.finditer(rb'\{"name":"(Stored\w+)","records":\[', data)}
        if set(headers) != set(original["rowCounts"]):
            raise ValueError("Original snapshot family inventory differs")
        item_keys = {row["key"] for row in records(data, headers["StoredItem"], original["rowCounts"]["StoredItem"])}
        for entity in KEY_FIELDS:
            for row in records(data, headers[entity], original["rowCounts"][entity]):
                attrs = {f["name"]: f["value"] for f in row["attributes"]}
                edges = {r["name"]: r["targetKeys"] for r in row["relationships"]}
                if entity == "StoredEvolution" and any(key not in item_keys for key in edges["item"]):
                    raise ValueError("Unknown item destination in original evolution")
                if key_for(entity, attrs, edges) != row["key"]:
                    raise ValueError(f"Original key does not resolve to its domain components: {entity}")
                game = attrs["z_game"].removeprefix("string:")
                if game not in definition["datasetIndex"]:
                    raise ValueError(f"Unknown dataset {game}")
                if entity == "StoredPokemonForm":
                    for family, edge in (("learnsets", "z_learnsetEntries"), ("evolutions", "z_evolutions")):
                        handles["relationships"].write(encode([family, game, row["key"], {edge: edges[edge]}]) + b"\n")
                    continue
                if "i_gameIndex" in attrs and attrs.pop("i_gameIndex") != "number:" + str(definition["datasetIndex"][game]):
                    raise ValueError(f"Inconsistent legacy game index on {row['key']}")
                shape = {"attributes": sorted(attrs), "relationships": sorted(edges)}
                if shape != definition["entities"].setdefault(entity, shape):
                    raise ValueError(f"Inconsistent legacy fields on {entity}")
                family = FAMILIES[entity]
                for kind, value in (("records", attrs), ("relationships", edges)):
                    handles[kind].write(encode([family, game, row["key"], value]) + b"\n")


class Bucket:
    def __init__(self):
        self.hash = hashlib.sha256()
        self.count = 0

    def add(self, line):
        self.hash.update(line)
        self.count += 1

    def result(self):
        return {"count": self.count, "sha256": self.hash.hexdigest()}


def metrics(scratch, definition):
    families = definition["families"]
    games = ["global", *definition["datasetIndex"]]
    result = {}
    for kind in KINDS:
        total = Bucket()
        by_family = {f: Bucket() for f in families}
        by_game = {g: Bucket() for g in games}
        by_both = {(f, g): Bucket() for f in families for g in games}
        with subprocess.Popen(["/usr/bin/sort", "-S", "64M", "-T", scratch, scratch / kind],
                              env=dict(os.environ, LC_ALL="C"), stdout=subprocess.PIPE) as sorter:
            previous = None
            for line in sorter.stdout:
                family, game, key, _ = json.loads(line)
                identity = (family, game, key)
                if identity == previous:
                    raise ValueError(f"Duplicate independent identity: {identity}")
                previous = identity
                for bucket in (total, by_family[family], by_game[game], by_both[family, game]):
                    bucket.add(line)
            if sorter.wait():
                raise RuntimeError("External sort failed")
        result[kind] = (total, by_family, by_game, by_both)

    def both(section, key=None):
        def bucket(kind):
            group = result[kind][section]
            return group if key is None else group[key]
        return {kind: bucket(kind).result() for kind in KINDS}

    return {"total": both(0), "byFamily": {f: both(1, f) for f in families},
            "byDataset": {g: both(2, g) for g in games},
            "byFamilyAndDataset": {f: {g: both(3, (f, g)) for g in games} for f in families}}


def derive(args):
    previous = authenticated(args.previous / "projection-manifest.json", PREVIOUS_PROJECTION)
    original = authenticated(args.capture / "manifest.json", ORIGINAL_MANIFEST)
    if previous["baselineManifestSHA256"] != ORIGINAL_MANIFEST or previous["semanticDigest"] != original["semanticDigest"]:
        raise ValueError("Frozen projections refer to different captures")
    prior_definition = authenticated(args.previous / "projection-definition.json", previous["artifactSHA256"]["projection-definition.json"])
    definition = {"version": 2, "families": list(FAMILIES.values()), "datasetIndex": prior_definition["datasetIndex"],
                  "entities": {}, "keyComponents": KEY_FIELDS,
                  "encoding": "Unsigned UTF-8 sorted compact JSON lines [family, dataset, schema-v2 domain key, value] with LF. Records carry typed z_ attributes. Relationships carry named destination-key arrays including empty arrays. Form membership has separate learnset and evolution streams."}
    with tempfile.TemporaryDirectory(dir=args.scratch) as temp:
        scratch = Path(temp)
        with ExitStack() as stack:
            handles = {kind: stack.enter_context((scratch / kind).open("xb")) for kind in KINDS}
            collect(args.capture, original, definition, handles)
        expected = metrics(scratch, definition)
    entries = authenticated(args.previous / "finding-multisets.json", previous["artifactSHA256"]["finding-multisets.json"])["entries"]
    for entry in entries:
        path = entry["key"]
        if (entry["phase"] == "preflight" and (path in EXTRA_INPUTS or path.startswith(("Research/TMs/", "Research/HMs/")))
                or entry["phase"] == "database" and entry["entity"] in FAMILIES):
            entry["scope"] = "projected"
    save(args.output / "projection-definition.json", definition)
    save(args.output / "finding-multisets.json", {"entries": entries})
    save(args.output / "metrics.json", expected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("capture", "previous", "scratch", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    derive(parser.parse_args())

