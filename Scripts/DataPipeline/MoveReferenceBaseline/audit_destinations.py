"""Check relationship destinations in the retained schema-v2 capture.

Run this file directly from the repository root. The capture is read twice. The first
pass indexes domain keys in a private SQLite file. The second resolves each
relationship and checks the two membership lists on each form.
"""

import argparse
from collections import Counter
from contextlib import closing
import hashlib
from io import TextIOWrapper
import json
from pathlib import Path
import sqlite3
import tempfile


SOURCE_PATH = Path(__file__).absolute()
STARTUP_SOURCE_SHA256 = hashlib.sha256(SOURCE_PATH.read_bytes()).hexdigest()
FROZEN = SOURCE_PATH.resolve().parent
EXPANDED_MANIFEST_SHA256 = "6ed53534a04fdc8584c98b5069e88aad281b2d1dddcae537a222265083aae322"
FORM = "StoredPokemonForm"
ENTRY = "StoredLearnsetEntry"
EVOLUTION = "StoredEvolution"
# None denotes a to-many set. Conditional to-one relationships are narrowed below.
RELATIONSHIPS = {
    "StoredMove": {},
    "StoredMachine": {"z_move": ("StoredMove", 1, 1)},
    ENTRY: {
        "z_form": (FORM, 1, 1), "z_move": ("StoredMove", 1, 1),
        "z_machine": ("StoredMachine", 0, 1), "z_fathers": ("StoredPokemon", 0, None),
    },
    EVOLUTION: {
        "z_from": (FORM, 1, 1), "z_to": (FORM, 1, 1), "ability": ("StoredAbility", 0, 1),
        "item": ("StoredItem", 0, 1), "move": ("StoredMove", 0, 1), "pokemon": ("StoredPokemon", 0, 1),
    },
    FORM: {"z_learnsetEntries": (ENTRY, 0, None), "z_evolutions": (EVOLUTION, 0, None)},
}
FAMILIES = set(RELATIONSHIPS) | {rule[0] for edges in RELATIONSHIPS.values() for rule in edges.values()}


class CaptureReader:
    """Decode one value at a time from the capture's compact, sorted-key JSON."""
    def __init__(self, stream):
        self.stream = stream
        self.decoder = json.JSONDecoder()
        self.buffer = ""
        self.pos = 0

    def refill(self):
        chunk = self.stream.read(65536)
        if not chunk:
            raise ValueError("Unexpected end of captured snapshot")
        self.buffer = self.buffer[self.pos:] + chunk
        self.pos = 0

    def expect(self, token):
        while len(self.buffer) - self.pos < len(token):
            self.refill()
        if not self.buffer.startswith(token, self.pos):
            raise ValueError(f"Expected {token!r} in captured snapshot")
        self.pos += len(token)

    def value(self):
        while True:
            try:
                value, self.pos = self.decoder.raw_decode(self.buffer, self.pos)
                return value
            except json.JSONDecodeError:
                self.refill()


def captured_rows(stream, counts):
    stream.seek(0)
    reader = CaptureReader(stream)
    reader.expect('{"datasets":')
    reader.value()
    reader.expect(',"entities":[')
    seen = set()
    for index in range(len(counts)):
        if index:
            reader.expect(",")
        reader.expect('{"name":')
        family = reader.value()
        if family not in counts or family in seen:
            raise ValueError(f"Unexpected captured family {family!r}")
        seen.add(family)
        reader.expect(',"records":[')
        for i in range(counts[family]):
            if i:
                reader.expect(",")
            yield family, reader.value()
        reader.expect("]}")
    reader.expect('],"modelFingerprint":')


def edge_lists(family, row):
    edges = {}
    rules = RELATIONSHIPS[family]
    for relation in row["relationships"]:
        name = relation["name"]
        if family == FORM and name not in rules:
            continue  # The other form relationships belong to the original projection.
        if name in edges or not isinstance(relation["targetKeys"], list):
            raise ValueError(f"{row['key']}.{name}: duplicate field or invalid destination list")
        edges[name] = relation["targetKeys"]
    if edges.keys() != rules.keys():
        raise ValueError(f"{row['key']}: relationship inventory differs: {sorted(edges.keys() ^ rules.keys())}")
    return edges


def cardinality(family, name, attrs, minimum, maximum):
    if family == ENTRY:
        method = attrs["z_learnsetType"]
        if name == "z_machine":
            required = int(method == "string:Machine")
            return required, required
        if name == "z_fathers" and method != "string:Breeding":
            return 0, 0
    if family == EVOLUTION:
        methods = {
            "item": ("string:levelUpHoldingItem", "string:tradeHoldingItem", "string:useItem"),
            "move": ("string:levelUpKnowingMove",),
            "pokemon": ("string:levelUpWithPartyMember", "string:tradeForPokemon"),
        }
        if name in methods:
            required = int(attrs["z_methodName"] in methods[name])
            return required, required
        if name == "ability":
            required = int("string:haveAbility" in (attrs["z_conditionName"], attrs["z_conditionName2"]))
            return required, required
    return minimum, maximum


def check_evolution_memberships(database):
    wrong = database.execute("""
        SELECT f.key, e.key
        FROM membership AS m JOIN form AS f ON f.key = m.formKey
        JOIN evolution AS e ON e.key = m.evolutionKey
        WHERE f.game <> e.game OR f.familyName <> e.familyName LIMIT 1
    """).fetchone()
    if wrong:
        raise ValueError(f"{wrong[0]}.z_evolutions: {wrong[1]} belongs to another game or family")

    # All forms in a family list the same rules. National admits one stored rule
    # per pair of display names. Families with no forms have no list to populate.
    missing = database.execute("""
        WITH owners AS (
            SELECT game, familyName, COUNT(*) AS formCount FROM form GROUP BY game, familyName
        ), coverage AS (
            SELECT e.key, e.game, e.familyName, src.name AS sourceName, dst.name AS targetName,
                   COUNT(m.formKey) AS listedForms
            FROM evolution AS e
            JOIN form AS src ON src.key = e.fromForm
            JOIN form AS dst ON dst.key = e.toForm
            LEFT JOIN membership AS m ON m.evolutionKey = e.key
            GROUP BY e.key
        )
        SELECT c.game, c.familyName, c.sourceName, c.targetName
        FROM coverage AS c JOIN owners AS o USING (game, familyName)
        GROUP BY c.game, c.familyName, c.sourceName, c.targetName,
                 CASE WHEN c.game <> 'string:national' THEN c.key END
        HAVING SUM(c.listedForms > 0) <> 1 OR SUM(c.listedForms) <> o.formCount
        LIMIT 1
    """).fetchone()
    if missing:
        raise ValueError(f"Inconsistent z_evolutions family lists for {missing}")


def audit_rows(read_rows, database):
    """Resolve exact captured keys. read_rows supplies a fresh iterator for each pass."""
    database.execute("""CREATE TABLE target (
        key TEXT PRIMARY KEY, game TEXT, ownerForm TEXT
    ) WITHOUT ROWID""")
    database.executescript("""
        CREATE TABLE form (key TEXT PRIMARY KEY, game TEXT NOT NULL, familyName TEXT NOT NULL, name TEXT NOT NULL)
            WITHOUT ROWID;
        CREATE TABLE evolution (key TEXT PRIMARY KEY, game TEXT NOT NULL, familyName TEXT NOT NULL,
                                fromForm TEXT NOT NULL, toForm TEXT NOT NULL) WITHOUT ROWID;
        CREATE TABLE membership (evolutionKey TEXT NOT NULL, formKey TEXT NOT NULL,
                                 PRIMARY KEY (evolutionKey, formKey)) WITHOUT ROWID;
    """)
    counts = Counter()
    for family, row in read_rows():
        counts[family] += 1
        if family not in FAMILIES:
            continue
        key = row["key"]
        if not key.startswith(family + ":"):
            raise ValueError(f"{family}: record key belongs to another family: {key}")
        attrs = {a["name"]: a["value"] for a in row["attributes"]}
        owner = None
        if family == ENTRY:
            forms = edge_lists(family, row)["z_form"]
            if len(forms) != 1:
                raise ValueError(f"{key}.z_form: expected one owner form, found {len(forms)}")
            owner = forms[0]
        try:
            database.execute("INSERT INTO target VALUES (?, ?, ?)", (key, attrs.get("z_game"), owner))
        except sqlite3.IntegrityError as error:
            raise ValueError(f"Duplicate captured destination: {key}") from error

    stats = {f"{family}.{field}": {"owners": 0, "emptyOwners": 0, "targets": 0}
             for family, rules in RELATIONSHIPS.items() for field in rules}
    cross_game_machines = fatherless_national = 0
    for family, row in read_rows():
        if family not in RELATIONSHIPS:
            continue
        key = row["key"]
        attrs = {a["name"]: a["value"] for a in row["attributes"]}
        edges = edge_lists(family, row)
        for field, (target_family, minimum, maximum) in RELATIONSHIPS[family].items():
            targets = edges[field]
            minimum, maximum = cardinality(family, field, attrs, minimum, maximum)
            if len(targets) < minimum or (maximum is not None and len(targets) > maximum):
                raise ValueError(f"{key}.{field}: invalid cardinality {len(targets)}")
            if maximum is None and len(set(targets)) != len(targets):
                raise ValueError(f"{key}.{field}: duplicate set member")
            bucket = stats[f"{family}.{field}"]
            bucket["owners"] += 1
            bucket["emptyOwners"] += not targets
            bucket["targets"] += len(targets)
            for target in targets:
                if not isinstance(target, str) or not target.startswith(target_family + ":"):
                    raise ValueError(f"{key}.{field}: expected {target_family}, got {target!r}")
                found = database.execute("SELECT game, ownerForm FROM target WHERE key = ?", (target,)).fetchone()
                if found is None:
                    raise ValueError(f"{key}.{field}: missing destination {target}")
                target_game, owner = found
                if field == "z_machine" and attrs["z_game"] != target_game:
                    if attrs["z_game"] != "string:national":
                        raise ValueError(f"{key}.{field}: unexpected cross-game machine {target}")
                    cross_game_machines += 1
                if field == "z_learnsetEntries" and owner != key:
                    raise ValueError(f"{key}.{field}: {target} belongs to {owner}")
        if family == FORM:
            database.execute("INSERT INTO form VALUES (?, ?, ?, ?)",
                             (key, attrs["z_game"], attrs["z_familyName"], attrs["z_name"]))
            database.executemany("INSERT INTO membership VALUES (?, ?)", ((e, key) for e in edges["z_evolutions"]))
        elif family == EVOLUTION:
            database.execute("INSERT INTO evolution VALUES (?, ?, ?, ?, ?)",
                             (key, attrs["z_game"], attrs["z_familyName"], edges["z_from"][0], edges["z_to"][0]))
        if (family == ENTRY and attrs["z_game"] == "string:national"
                and attrs["z_learnsetType"] == "string:Breeding" and not edges["z_fathers"]):
            fatherless_national += 1

    # Every listed entry has the right owner and occurs once in that owner's set.
    if stats[f"{FORM}.z_learnsetEntries"]["targets"] != counts[ENTRY]:
        raise ValueError("A captured learnset entry is absent from its owner's z_learnsetEntries")
    check_evolution_memberships(database)
    listed, non_endpoint = database.execute("""
        SELECT COUNT(DISTINCT e.key), COUNT(CASE WHEN m.formKey NOT IN (e.fromForm, e.toForm) THEN 1 END)
        FROM membership AS m JOIN evolution AS e ON e.key = m.evolutionKey
    """).fetchone()
    return {"captureRows": dict(counts), "relationships": stats,
            "nationalCrossGameMachineLinks": cross_game_machines,
            "nationalBreedingEntriesWithoutFathers": fatherless_national,
            "nonEndpointEvolutionMemberships": non_endpoint,
            "evolutionsWithoutMembership": counts[EVOLUTION] - listed}


def audit_capture(capture, scratch):
    hashes = {}

    def checked(path, label, expected):
        data = path.read_bytes()
        hashes[label] = hashlib.sha256(data).hexdigest()
        if hashes[label] != expected:
            raise ValueError(f"Frozen input digest mismatch: {path}")
        return data

    def manifest(directory, expected):
        name = "projection-manifest.json"
        frozen = json.loads(checked(directory / name, f"{directory.name}/{name}", expected))
        for name, digest in frozen["artifactSHA256"].items():
            checked(directory / name, f"{directory.name}/{name}", digest)
        return frozen

    expanded = manifest(FROZEN, EXPANDED_MANIFEST_SHA256)
    previous = FROZEN.with_name("PokemonReferenceBaseline")
    manifest(previous, expanded["previousProjectionSHA256"])
    checked(previous / "manifest.json", previous.name + "/manifest.json", expanded["baselineManifestSHA256"])
    original = json.loads(checked(capture / "manifest.json", "capture/manifest.json", expanded["baselineManifestSHA256"]))
    snapshot = capture / "canonical-snapshot.json"
    with snapshot.open("rb") as source:
        snapshot_hash = hashlib.sha256()
        while chunk := source.read(1024 * 1024):
            snapshot_hash.update(chunk)
        digest = snapshot_hash.hexdigest()
        hashes["capture/canonical-snapshot.json"] = digest
        if digest != expanded["semanticDigest"] or digest != original["sha256"][snapshot.name]:
            raise ValueError("Original snapshot digest mismatch")
        source.seek(0)
        with tempfile.TemporaryDirectory(dir=scratch, prefix="destination-audit-") as work:
            with closing(sqlite3.connect(Path(work) / "destinations.sqlite")) as database:
                with TextIOWrapper(source, encoding="utf-8") as stream:
                    observed = audit_rows(lambda: captured_rows(stream, original["rowCounts"]), database)
    return {"status": "PASS", "auditSourceSHA256": STARTUP_SOURCE_SHA256,
            "inputIdentitySHA256": expanded["inputIdentitySHA256"], "inputSHA256": hashes, "observed": observed}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, required=True, help="Original semantic-capture directory")
    parser.add_argument("--scratch", type=Path, required=True, help="Parent directory for the temporary SQLite index")
    parser.add_argument("--receipt", type=Path, required=True, help="New JSON file for a successful audit")
    args = parser.parse_args()
    if args.receipt.exists():
        parser.error(f"Receipt already exists: {args.receipt}")
    result = audit_capture(args.capture, args.scratch)
    if hashlib.sha256(SOURCE_PATH.read_bytes()).hexdigest() != STARTUP_SOURCE_SHA256:
        raise ValueError("Audit source changed during execution")
    with args.receipt.open("x", encoding="utf-8") as receipt:
        json.dump(result, receipt, indent=2, sort_keys=True)
        receipt.write("\n")


if __name__ == "__main__":
    main()
