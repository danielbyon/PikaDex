"""Project persisted reference records using the frozen schema-v2 capture convention."""

import hashlib
import heapq
import json
import struct
import tempfile
from contextlib import ExitStack
from pathlib import Path
from collections import Counter, defaultdict
from itertools import chain

KINDS = ("records", "relationships")
SLOTS = ("primary", "secondary", "hidden")
STATS = ("baseStats", "evYield")
SCOPED_INPUTS = {
    "Research/Pokemon.tsv", "Research/PokemonForms.tsv", "Research/AbilityExternalLinks.tsv",
    "Research/AbilitiesGeneration9.json", "Crawlers/Data/Abilities.json",
}
COEXISTENCE_FAMILIES = ("locations", "maps", "encounters", "items", "bagItems", "berryDetails")
COEXISTENCE_SCALAR_FIELDS = {
    "StoredLocation": ["i_nameIndex", "z_bulbapediaURL", "z_canonicalName", "z_game", "z_name", "z_pokemonDBURL", "z_region"],
    "StoredLocationMap": ["z_areaName", "z_filename"],
    "StoredLocationPokemon": ["detail", "z_area", "z_captureMethod", "z_encounterCondition", "z_encounterRate",
                              "z_encounterRateType", "z_game", "z_levelHigh", "z_levelLow", "z_timeOfDay"],
    "StoredItem": ["i_gameIndex", "i_nameIndex", "z_bulbapediaURL", "z_canonicalName", "z_game",
                   "z_generationIntroduced", "z_imageName", "z_itemDescription", "z_itemType", "z_name",
                   "z_pokemonDBURL"],
    "StoredBagItemInfo": ["cost", "sell", "z_itemDescription", "z_pocket"],
    "StoredBerryItemInfo": ["bitter", "dry", "sizeInCm", "sour", "spicy", "sweet", "z_firmness",
                             "z_itemDescription"],
}
COEXISTENCE_RELATIONSHIPS = {
    "StoredLocation": {"locationPokemon", "z_maps"},
    "StoredLocationMap": {"z_location"},
    "StoredLocationPokemon": {"z_location", "z_pokemon"},
    "StoredItem": {"bagInfo", "berryInfo"},
    "StoredBagItemInfo": {"z_item"},
    "StoredBerryItemInfo": {"z_item"},
}
COEXISTENCE_INPUTS = {
    "Data/PokemonLocations.json", "Data/PokemonWildDen.json", "Data/BulbapediaItems.json", "Data/PokemonDBItems.json",
    "Crawlers/Data/PokemonLocations.json", "Crawlers/Data/PokemonWildDen.json",
    "Crawlers/Data/BulbapediaItems.json", "Crawlers/Data/PokemonDBItems.json",
    "Research/ManualPokemonLocations.json", "Research/LocationExternalLinks.tsv", "Research/LocationMaps.tsv",
    "Research/Berries.tsv", "Research/ItemExternalLinksBulbapedia.tsv", "Research/ItemExternalLinksPokemonDB.tsv",
}


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def typed_scalar(value, decimal_strings=None):
    """Match the scalar strings produced by CanonicalSnapshotBuilder for catalog fields."""
    if value is None:
        return "null"
    if isinstance(value, str):
        return "string:" + value
    if type(value) is float:
        bits = format(struct.unpack(">Q", struct.pack(">d", value))[0], "x")
        if decimal_strings is None or bits not in decimal_strings:
            raise ValueError(f"no NSNumber rendering for stored Double bit pattern {bits}")
        return "number:" + decimal_strings[bits]
    if type(value) is int:
        return "number:" + str(value)
    raise ValueError(f"unsupported catalog scalar {value!r}")


def integer(value):
    if not value.startswith("number:"):
        raise ValueError(f"expected an integer, found {value!r}")
    return int(value[7:])


def string(value):
    if not value.startswith("string:"):
        raise ValueError(f"expected text, found {value!r}")
    return value[7:]


def put_unique(mapping, key, value):
    if key in mapping:
        raise ValueError(f"duplicate identity {key!r}")
    mapping[key] = value


class Projection:
    """Sort bounded runs in private scratch and hash the four frozen bucket levels."""

    def __init__(self, families, datasets, scratch=None, run_bytes=16 * 1024 * 1024):
        self.families = tuple(families)
        self.datasets = ("global", *datasets)
        self.scratch = scratch
        self.run_bytes = run_bytes
        self.pending = defaultdict(dict)
        self.runs = defaultdict(list)
        self.size = 0
        self.temp = None
        self.next_file = 0

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self.temp:
            self.temp.cleanup()

    def _path(self):
        if self.temp is None:
            self.temp = tempfile.TemporaryDirectory(dir=self.scratch, prefix="projection-")
        self.next_file += 1
        return Path(self.temp.name) / str(self.next_file)

    def emit(self, family, dataset, kind, key, value):
        if family not in self.families or dataset not in self.datasets or kind not in KINDS:
            raise ValueError(f"unexpected projection bucket {(family, dataset, kind)!r}")
        # Include the following comma so byte order also holds for numeric keys.
        identity = encode(key) + b","
        payload = encode(value)
        bucket = self.pending[family, dataset, kind]
        if identity in bucket:
            raise ValueError(f"duplicate semantic identity {(family, dataset, kind, key)!r}")
        bucket[identity] = payload
        self.size += len(identity) + len(payload) + 128
        if self.size >= self.run_bytes:
            self._spill()

    def _spill(self):
        for bucket, values in self.pending.items():
            path = self._path()
            with path.open("xb") as stream:
                for key, payload in sorted(values.items()):
                    stream.write(key + b"\t" + payload + b"\n")
            self.runs[bucket].append(path)
        self.pending.clear()
        self.size = 0

    @staticmethod
    def _merged(paths):
        with ExitStack() as stack:
            yield from heapq.merge(*(stack.enter_context(p.open("rb")) for p in paths))

    def entries(self, bucket):
        """Yield unique encoded keys and values in snapshot order, including across runs."""
        paths = self.runs[bucket]
        while len(paths) > 32:
            group = paths[:32]
            merged = self._path()
            with merged.open("xb") as stream:
                stream.writelines(self._merged(group))
            for path in group:
                path.unlink()
            paths[:] = [*paths[32:], merged]
        memory = (key + b"\t" + value + b"\n" for key, value in sorted(self.pending.get(bucket, {}).items()))
        previous = None
        for line in heapq.merge(self._merged(paths), memory):
            key, value = line[:-1].split(b"\t", 1)
            if key == previous:
                raise ValueError(f"duplicate semantic identity {bucket!r} {key[:-1].decode()}")
            previous = key
            yield key, value

    def metrics(self):
        hashes, counts = {}, Counter()
        def result(*scope):
            return {kind: {"count": counts[(*scope, kind)], "sha256": hashes[(*scope, kind)].hexdigest()}
                    for kind in KINDS}

        for f in sorted(self.families, key=encode):
            for g in sorted(self.datasets, key=encode):
                prefix = encode([f, g])[:-1] + b","
                for kind in KINDS:
                    scopes = [(kind,), ("family", f, kind), ("dataset", g, kind), ("bucket", f, g, kind)]
                    for scope in scopes:
                        if scope not in hashes:
                            hashes[scope] = hashlib.sha256()
                    digests = [hashes[scope] for scope in scopes]
                    count = 0
                    for key, value in self.entries((f, g, kind)):
                        line = prefix + key + value + b"]\n"
                        for digest in digests:
                            digest.update(line)
                        count += 1
                    for scope in scopes:
                        counts[scope] += count
        return {
            "total": result(),
            "byFamily": {f: result("family", f) for f in self.families},
            "byDataset": {g: result("dataset", g) for g in self.datasets},
            "byFamilyAndDataset": {f: {g: result("bucket", f, g) for g in self.datasets} for f in self.families},
        }


def legacy_rows(directory, entity):
    """Swift exports public Core Data snapshot records from the actual legacy candidate."""
    with (directory / (entity + ".jsonl")).open("rb") as source:
        for line in source:
            row = json.loads(line)
            attrs, rels = {}, {}
            for field in row["attributes"]:
                put_unique(attrs, field["name"], field["value"])
            for edge in row["relationships"]:
                put_unique(rels, edge["name"], edge["targetKeys"])
            yield row["key"], attrs, rels


def project(definition, read_rows, observe=None, *, scratch=None):
    with Projection(definition["families"], definition["datasetIndex"], scratch) as projection:
        def emit(family, game, kind, key, value):
            projection.emit(family, game, kind, key, value)
            if observe is not None:
                observe(family, game, kind, key, value)
        write_pokemon_rows(definition, read_rows, emit)
        return projection.metrics()


def write_pokemon_rows(definition, read_rows, emit):
    """Apply the same keys, scalars and named edges as the retained capture helper."""
    games = definition["datasetIndex"]
    fields = definition["retainedSchemaV2ScalarFields"]

    def records(entity):
        expected = set(fields[entity])
        seen = set()
        for key, attrs, rels in read_rows(entity):
            if key in seen:
                raise ValueError(f"duplicate {entity} key {key!r}")
            seen.add(key)
            payload = {k[2:]: v for k, v in attrs.items() if k.startswith("z_")}
            if {k for k in attrs if k.startswith("z_")} != expected:
                raise ValueError(f"{entity} {key!r} has different scalar fields from the frozen projection")
            yield key, attrs, rels, payload

    def one(rels, name):
        targets = rels[name]
        if len(targets) != 1:
            raise ValueError(f"expected exactly one {name} destination, found {len(targets)}")
        return targets[0]

    abilities = {}
    for key, _, _, payload in records("StoredAbility"):
        name = string(payload["name"])
        abilities[key] = name
        emit("abilities", "global", "records", ["ability", name], {k: v for k, v in payload.items() if k not in games})
        for game in games:
            emit("abilities", game, "records", ["description", name], payload.get(game, "null"))

    pokemon, dex, orders, indices = {}, {}, {}, {}
    for key, attrs, rels, payload in records("StoredPokemon"):
        game = string(payload["game"])
        ident = [game, integer(payload["index"])]
        index = integer(attrs["i_gameIndex"])
        if indices.setdefault(game, index) != index:
            raise ValueError(f"inconsistent databaseIndex for {game}")
        pokemon[key] = ident
        put_unique(dex, one(rels, "z_pokedexNumbers"), ident)
        orders[key] = rels["z_forms"]
        emit("pokemon", game, "records", ident, payload)
        emit("pokemon", game, "relationships", [ident, "pokedexNumbers"], ident)
    if indices != games:
        raise ValueError("dataset index coverage differs from the frozen projection")
    for game, index in indices.items():
        emit("dataset", game, "records", [game], {"databaseIndex": index})

    forms, stats = {}, {}
    for key, _, rels, payload in records("StoredPokemonForm"):
        game = string(payload["game"])
        ident = [game, integer(payload["index"]), integer(payload["formIndex"]), string(payload["name"])]
        parent = pokemon[one(rels, "z_pokemon")]
        if ident[:2] != parent:
            raise ValueError(f"wrong owner for form {ident}")
        forms[key] = ident
        emit("formsAndStats", game, "records", ["form", *ident], payload)
        emit("formsAndStats", game, "relationships", [ident, "pokemon"], parent)
        for role in STATS:
            put_unique(stats, one(rels, "z_" + role), (ident, role))
            emit("formsAndStats", game, "relationships", [ident, role], [*ident, role])
        for role in SLOTS:
            names = [abilities[t] for t in rels["z_" + role + "Ability"]]
            if len(names) > 1:
                raise ValueError(f"multiple {role} abilities for {ident}")
            emit("abilities", game, "relationships", [ident, role], names)

    members = set()
    for owner, keys in orders.items():
        parent = pokemon[owner]
        children = sorted((forms[k] for k in keys), key=lambda c: c[2])
        if (not children or any(c[:2] != parent for c in children)
                or [c[2] for c in children] != list(range(len(children)))
                or len({c[3] for c in children}) != len(children)):
            raise ValueError(f"wrong or repeated form membership/order for {parent}")
        members.update(keys)
        emit("pokemon", parent[0], "relationships", [parent, "forms"], children)
    if members != forms.keys():
        raise ValueError("some forms have no parent membership")

    for key, _, _, payload in records("StoredStats"):
        ident, role = stats.pop(key)
        emit("formsAndStats", ident[0], "records", ["stats", *ident, role], payload)
    if stats:
        raise ValueError("missing referenced stats records")
    for key, _, rels, payload in records("StoredPokedexNumbers"):
        owner = dex.pop(key)
        if owner != pokemon[one(rels, "z_pokemon")]:
            raise ValueError(f"wrong dex owner for {owner}")
        numbers = {k: integer(v) for k, v in payload.items()}
        emit("pokedexNumbers", owner[0], "records", owner, {k: None if n == -1 else n for k, n in numbers.items()})
        emit("pokedexNumbers", owner[0], "relationships", [owner, "pokemon"], owner)
    if dex:
        raise ValueError("missing referenced Pokédex number records")


def write_catalog_coexistence_rows(definition, read_rows, emit):
    """Project location and item records with every persisted scalar and named edge."""
    if definition["semanticScalarFields"] != COEXISTENCE_SCALAR_FIELDS:
        raise ValueError("catalog coexistence scalar schema differs from the reviewed projection")
    datasets = definition["datasetIndex"]
    location_games, item_games = {}, {}
    location_keys, map_keys, encounter_keys = set(), set(), set()
    item_keys, bag_keys, berry_keys = set(), set(), set()

    def records(entity, family):
        expected = set(COEXISTENCE_SCALAR_FIELDS[entity])
        relationships = COEXISTENCE_RELATIONSHIPS[entity]
        grouped = {}
        for key, attrs, rels in read_rows(entity):
            if set(attrs) - {"i_gameIndex", "i_nameIndex"} != expected - {"i_gameIndex", "i_nameIndex"}:
                raise ValueError(f"{entity} {key!r} has different semantic scalar fields")
            if set(rels) != relationships:
                raise ValueError(f"{entity} {key!r} has different relationship fields")
            for name in relationships:
                if not isinstance(rels[name], list):
                    raise ValueError(f"{entity} {key!r} relationship {name} is not an ordered key array")
            grouped.setdefault(key, []).append((attrs, rels))
        for key in sorted(grouped, key=encode):
            rows = sorted(grouped[key], key=lambda row: encode([
                {name: row[0][name] for name in COEXISTENCE_SCALAR_FIELDS[entity]}, row[1],
            ]))
            for ordinal, (attrs, rels) in enumerate(rows):
                identity = key if len(rows) == 1 else [key, ordinal]
                payload = {name: attrs[name] for name in COEXISTENCE_SCALAR_FIELDS[entity]}
                game = dataset_for(entity, attrs, rels)
                emit(family, game, "records", [entity, identity], payload)
                for name in sorted(relationships):
                    emit(family, game, "relationships", [identity, name], rels[name])
                yield key, attrs, rels

    def dataset_for(entity, attrs, rels):
        if entity in ("StoredLocation", "StoredLocationPokemon", "StoredItem"):
            game = string(attrs["z_game"])
        else:
            relationship = "z_location" if entity == "StoredLocationMap" else "z_item"
            targets = rels[relationship]
            if len(targets) != 1:
                raise ValueError(f"{entity} requires exactly one {relationship} destination")
            owners = location_games if entity == "StoredLocationMap" else item_games
            try:
                game = owners[targets[0]]
            except KeyError as error:
                raise ValueError(f"{entity} references an unknown {relationship} destination") from error
        if game not in datasets:
            raise ValueError(f"{entity} references unknown dataset {game!r}")
        return game

    for key, attrs, _ in records("StoredLocation", "locations"):
        location_games[key] = string(attrs["z_game"])
        location_keys.add(key)

    for key, attrs, _ in records("StoredItem", "items"):
        item_games[key] = string(attrs["z_game"])
        item_keys.add(key)

    for key, _, rels in records("StoredLocationMap", "maps"):
        if not rels["z_location"] or any(target not in location_keys for target in rels["z_location"]):
            raise ValueError(f"StoredLocationMap {key!r} has a missing location target")
        map_keys.add(key)

    for key, _, rels in records("StoredLocationPokemon", "encounters"):
        if len(rels["z_location"]) != 1 or any(target not in location_keys for target in rels["z_location"]):
            raise ValueError(f"StoredLocationPokemon {key!r} has an invalid location target")
        if len(rels["z_pokemon"]) > 1:
            raise ValueError(f"StoredLocationPokemon {key!r} has multiple Pokémon targets")
        encounter_keys.add(key)

    for key, _, rels in records("StoredBagItemInfo", "bagItems"):
        if len(rels["z_item"]) != 1 or any(target not in item_keys for target in rels["z_item"]):
            raise ValueError(f"StoredBagItemInfo {key!r} has an invalid item target")
        bag_keys.add(key)

    for key, _, rels in records("StoredBerryItemInfo", "berryDetails"):
        if len(rels["z_item"]) != 1 or any(target not in item_keys for target in rels["z_item"]):
            raise ValueError(f"StoredBerryItemInfo {key!r} has an invalid item target")
        berry_keys.add(key)

    for key, _, rels in read_rows("StoredLocation"):
        if any(target not in map_keys for target in rels["z_maps"]):
            raise ValueError(f"StoredLocation {key!r} references an unknown map")
        if any(target not in encounter_keys for target in rels["locationPokemon"]):
            raise ValueError(f"StoredLocation {key!r} references an unknown encounter")
    for key, _, rels in read_rows("StoredItem"):
        if any(target not in bag_keys for target in rels["bagInfo"]):
            raise ValueError(f"StoredItem {key!r} references unknown bag details")
        if any(target not in berry_keys for target in rels["berryInfo"]):
            raise ValueError(f"StoredItem {key!r} references unknown berry details")


def project_catalog_coexistence(definition, read_rows, observe=None, *, scratch=None):
    with Projection(COEXISTENCE_FAMILIES, definition["datasetIndex"], scratch) as projection:
        def emit(family, game, kind, key, value):
            projection.emit(family, game, kind, key, value)
            if observe is not None:
                observe(family, game, kind, key, value)

        write_catalog_coexistence_rows(definition, read_rows, emit)
        return projection.metrics()


def finding_entries(preflight, validation, definition, *, inputs=SCOPED_INPUTS, prefixes=("Research/PokedexNumbers/",)):
    """Classify the two observed phases exactly as the immutable baseline does."""
    counts = Counter()
    for phase, item in chain((("preflight", i) for i in preflight), (("database", i) for i in validation)):
        if phase == "preflight":
            scoped = item["key"] in inputs or item["key"].startswith(prefixes)
        else:
            entities = set(definition.get("retainedSchemaV2ScalarFields", {}))
            entities.update(definition.get("semanticScalarFields", {}))
            scoped = item["entity"] in entities
        counts[encode(dict(item, phase=phase, scope="projected" if scoped else "outsideProjection"))] += 1
    return [dict(json.loads(key), occurrences=counts[key]) for key in sorted(counts)]


def finding_changes(expected, actual):
    """Count additions and disappearances, retaining severity and duplicate-group detail."""
    def counts(entries):
        result = Counter()
        for entry in entries:
            identity = {k: entry[k] for k in ("phase", "scope", "code", "entity", "key", "message", "severity")}
            result[encode(identity)] += entry["occurrences"]
        return result
    before, after = counts(expected), counts(actual)
    return [dict(json.loads(k), baselineOccurrences=before[k], candidateOccurrences=after[k])
            for k in sorted(before.keys() | after.keys()) if before[k] != after[k]]
