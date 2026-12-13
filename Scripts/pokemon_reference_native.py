"""Read the partial native SQLite schema using its declared tables and foreign keys."""

import base64
import hashlib
import sqlite3
from collections import Counter, defaultdict

from Scripts.pokemon_reference_projection import (
    COEXISTENCE_SCALAR_FIELDS, SLOTS, STATS, encode, put_unique, typed_scalar,
)


def canonical_key(entity, *fields):
    return stable_key(entity, [typed_scalar(field) for field in fields])


def stable_key(entity, components):
    return entity + ":" + ".".join(base64.b64encode(value.encode()).decode() for value in components)


class NativeRows:
    """Translate native ownership and roles into the record shape shared by both readers."""

    def __init__(self, db, definition, decimal_strings):
        self.db = db
        self.db.row_factory = sqlite3.Row
        self.definition = definition
        self.decimal_strings = decimal_strings
        self._coexistence_cache = None
        self.games = dict(db.execute("SELECT game, databaseIndex FROM dataset"))
        if self.games != definition["datasetIndex"]:
            raise ValueError("native dataset identities or database indices differ from the frozen projection")
        self.parents = dict(db.execute("SELECT id, pokemonID FROM pokemonForm"))
        self.children = defaultdict(list)
        for form, parent in self.parents.items():
            self.children[parent].append(form)
        self.species = {r[0]: (r[1], r[2]) for r in db.execute("SELECT id, dataset, speciesIndex FROM pokemon")}
        self.descriptions = defaultdict(dict)
        for name, game, text in db.execute("SELECT abilityName, dataset, description FROM abilityDescription"):
            put_unique(self.descriptions[name], game, text)
        self.slots = defaultdict(dict)
        for form, role, name in db.execute("SELECT formID, role, abilityName FROM formAbility"):
            if role not in SLOTS:
                raise ValueError(f"unknown ability role {role!r}")
            put_unique(self.slots[form], role, name)
        self.stat_roles = defaultdict(set)
        for form, role in db.execute("SELECT formID, role FROM formStats"):
            if role not in STATS or role in self.stat_roles[form]:
                raise ValueError(f"invalid or duplicate stat role {form}/{role}")
            self.stat_roles[form].add(role)
        self.dex = defaultdict(dict)
        for owner, kind, value in db.execute("SELECT pokemonID, dexKind, number FROM pokedexNumber"):
            if kind not in definition["dexKinds"] or type(value) is not int or value < 0:
                raise ValueError(f"invalid stored Pokédex number {(owner, kind, value)!r}")
            put_unique(self.dex[owner], kind, value)

    def fields(self, entity, row):
        return {key: typed_scalar(row[key[2:]], self.decimal_strings)
                for key in self.definition["retainedSchemaV2ScalarFields"][entity]}

    def records(self, entity):
        if entity == "StoredAbility":
            return self.abilities()
        if entity == "StoredPokemon":
            return self.pokemon()
        if entity == "StoredPokemonForm":
            return self.forms()
        if entity == "StoredStats":
            return self.stats()
        if entity == "StoredPokedexNumbers":
            return self.numbers()
        if entity in COEXISTENCE_SCALAR_FIELDS:
            return self.coexistence_records(entity)
        raise ValueError(f"unknown reference entity {entity}")

    def coexistence_records(self, entity):
        rows = self._coexistence_rows()
        try:
            return iter(rows[entity])
        except KeyError as error:
            raise ValueError(f"unknown coexistence entity {entity}") from error

    def _coexistence_rows(self):
        if self._coexistence_cache is not None:
            return self._coexistence_cache

        locations = {row["id"]: dict(row) for row in self.db.execute("SELECT * FROM location")}
        maps = [dict(row) for row in self.db.execute("SELECT * FROM locationMap")]
        encounters = [dict(row) for row in self.db.execute("SELECT * FROM locationPokemon")]
        items = {row["id"]: dict(row) for row in self.db.execute("SELECT * FROM item")}
        bags = [dict(row) for row in self.db.execute("SELECT * FROM bagItemInfo")]
        berries = [dict(row) for row in self.db.execute("SELECT * FROM berryItemInfo")]

        location_keys = {
            ident: canonical_key("StoredLocation", row["dataset"], row["region"], row["name"])
            for ident, row in locations.items()
        }
        item_keys = {
            ident: canonical_key("StoredItem", row["dataset"], row["name"])
            for ident, row in items.items()
        }
        pokemon_keys = {
            ident: canonical_key("StoredPokemon", game, species)
            for ident, (game, species) in self.species.items()
        }
        forms = {}
        for row in self.db.execute("""
            SELECT f.id, f.ordinal, f.name, p.dataset, p.speciesIndex
            FROM pokemonForm AS f JOIN pokemon AS p ON p.id = f.pokemonID
        """):
            forms[row["id"]] = canonical_key(
                "StoredPokemonForm", row["dataset"], row["speciesIndex"], row["ordinal"], row["name"]
            )

        location_keys_by_id = {ident: key for ident, key in location_keys.items()}
        map_keys = {}
        maps_by_location = defaultdict(list)
        for row in maps:
            location_key = location_keys_by_id[row["locationID"]]
            key = stable_key("StoredLocationMap", [
                location_key, typed_scalar(row["areaName"]), typed_scalar(row["filename"]),
            ])
            map_keys[row["id"]] = key
            maps_by_location[row["locationID"]].append(key)

        encounters_by_location = defaultdict(list)
        encounter_keys = {}
        for row in encounters:
            location_key = location_keys_by_id[row["locationID"]]
            pokemon_key = pokemon_keys.get(row["pokemonID"], "")
            components = [
                typed_scalar(row["dataset"]), location_key, pokemon_key, typed_scalar(row["detail"]),
                typed_scalar(row["area"]), typed_scalar(row["captureMethod"]),
                typed_scalar(row["encounterCondition"]), typed_scalar(row["encounterRate"]),
                typed_scalar(row["encounterRateType"]), typed_scalar(row["levelLow"]),
                typed_scalar(row["levelHigh"]), typed_scalar(row["timeOfDay"]),
            ]
            key = stable_key("StoredLocationPokemon", components)
            encounter_keys[row["id"]] = key
            encounters_by_location[row["locationID"]].append(key)

        bag_keys = {}
        bags_by_item = defaultdict(list)
        for row in bags:
            item_key = item_keys[row["itemID"]]
            key = stable_key("StoredBagItemInfo", [item_key])
            bag_keys[row["itemID"]] = key
            bags_by_item[row["itemID"]].append(key)

        berry_keys = {}
        berries_by_item = defaultdict(list)
        for row in berries:
            item_key = item_keys[row["itemID"]]
            key = stable_key("StoredBerryItemInfo", [item_key])
            berry_keys[row["itemID"]] = key
            berries_by_item[row["itemID"]].append(key)

        def record(entity, key, values, relationships):
            if set(values) != set(COEXISTENCE_SCALAR_FIELDS[entity]):
                raise ValueError(f"native {entity} scalar schema does not match the catalog projection")
            if set(relationships) != {
                "StoredLocation": {"locationPokemon", "z_maps"},
                "StoredLocationMap": {"z_location"},
                "StoredLocationPokemon": {"z_location", "z_pokemon"},
                "StoredItem": {"bagInfo", "berryInfo"},
                "StoredBagItemInfo": {"z_item"},
                "StoredBerryItemInfo": {"z_item"},
            }[entity]:
                raise ValueError(f"native {entity} relationship schema does not match the catalog projection")
            return key, values, relationships

        result = {entity: [] for entity in COEXISTENCE_SCALAR_FIELDS}
        for ident, row in locations.items():
            key = location_keys[ident]
            values = {
                "i_nameIndex": typed_scalar(row["nameIndex"]),
                "z_bulbapediaURL": typed_scalar(row["bulbapediaURL"]),
                "z_canonicalName": typed_scalar(row["canonicalName"]),
                "z_game": typed_scalar(row["dataset"]), "z_name": typed_scalar(row["name"]),
                "z_pokemonDBURL": typed_scalar(row["pokemonDBURL"]), "z_region": typed_scalar(row["region"]),
            }
            relationships = {
                "locationPokemon": sorted(encounters_by_location[ident]),
                "z_maps": sorted(maps_by_location[ident]),
            }
            result["StoredLocation"].append(record("StoredLocation", key, values, relationships))

        for row in maps:
            location_key = location_keys_by_id[row["locationID"]]
            result["StoredLocationMap"].append(record(
                "StoredLocationMap", map_keys[row["id"]],
                {"z_areaName": typed_scalar(row["areaName"]), "z_filename": typed_scalar(row["filename"])},
                {"z_location": [location_key]},
            ))

        for row in encounters:
            location_key = location_keys_by_id[row["locationID"]]
            pokemon_key = pokemon_keys.get(row["pokemonID"])
            values = {
                "detail": typed_scalar(row["detail"]), "z_area": typed_scalar(row["area"]),
                "z_captureMethod": typed_scalar(row["captureMethod"]),
                "z_encounterCondition": typed_scalar(row["encounterCondition"]),
                "z_encounterRate": typed_scalar(row["encounterRate"]),
                "z_encounterRateType": typed_scalar(row["encounterRateType"]),
                "z_game": typed_scalar(row["dataset"]), "z_levelHigh": typed_scalar(row["levelHigh"]),
                "z_levelLow": typed_scalar(row["levelLow"]), "z_timeOfDay": typed_scalar(row["timeOfDay"]),
            }
            relationships = {"z_location": [location_key], "z_pokemon": [pokemon_key] if pokemon_key else []}
            result["StoredLocationPokemon"].append(
                record("StoredLocationPokemon", encounter_keys[row["id"]], values, relationships)
            )

        for ident, row in items.items():
            key = item_keys[ident]
            dataset = row["dataset"]
            values = {
                "i_gameIndex": typed_scalar(self.games[dataset]), "i_nameIndex": typed_scalar(row["nameIndex"]),
                "z_bulbapediaURL": typed_scalar(row["bulbapediaURL"]),
                "z_canonicalName": typed_scalar(row["canonicalName"]), "z_game": typed_scalar(dataset),
                "z_generationIntroduced": typed_scalar(row["generationIntroduced"]),
                "z_imageName": typed_scalar(row["imageName"]),
                "z_itemDescription": typed_scalar(row["itemDescription"]),
                "z_itemType": typed_scalar(row["itemType"]), "z_name": typed_scalar(row["name"]),
                "z_pokemonDBURL": typed_scalar(row["pokemonDBURL"]),
            }
            relationships = {
                "bagInfo": sorted(bags_by_item[ident]), "berryInfo": sorted(berries_by_item[ident]),
            }
            result["StoredItem"].append(record("StoredItem", key, values, relationships))

        for row in bags:
            item_key = item_keys[row["itemID"]]
            values = {
                "cost": typed_scalar(row["cost"]), "sell": typed_scalar(row["sell"]),
                "z_itemDescription": typed_scalar(row["itemDescription"]), "z_pocket": typed_scalar(row["pocket"]),
            }
            result["StoredBagItemInfo"].append(
                record("StoredBagItemInfo", bag_keys[row["itemID"]], values, {"z_item": [item_key]})
            )

        for row in berries:
            item_key = item_keys[row["itemID"]]
            values = {
                "bitter": typed_scalar(row["bitter"]), "dry": typed_scalar(row["dry"]),
                "sizeInCm": typed_scalar(row["sizeInCm"], self.decimal_strings),
                "sour": typed_scalar(row["sour"]), "spicy": typed_scalar(row["spicy"]),
                "sweet": typed_scalar(row["sweet"]), "z_firmness": typed_scalar(row["firmness"]),
                "z_itemDescription": typed_scalar(row["itemDescription"]),
            }
            result["StoredBerryItemInfo"].append(
                record("StoredBerryItemInfo", berry_keys[row["itemID"]], values, {"z_item": [item_key]})
            )

        self._coexistence_cache = result
        return result

    def abilities(self):
        for row in self.db.execute("SELECT * FROM ability"):
            values = dict(row)
            name = row["name"]
            texts = self.descriptions[name]
            for game in self.games:
                values[game] = texts.get(game)
            if any("z_" + game not in self.definition["retainedSchemaV2ScalarFields"]["StoredAbility"] for game in texts):
                raise ValueError(f"description with no legacy dataset field for {name!r}")
            yield name, self.fields("StoredAbility", values), {}

    def pokemon(self):
        for row in self.db.execute("SELECT *, dataset AS game, speciesIndex AS 'index' FROM pokemon"):
            owner = row["id"]
            attrs = self.fields("StoredPokemon", row)
            attrs["i_gameIndex"] = typed_scalar(self.games[row["game"]])
            yield owner, attrs, {"z_forms": self.children[owner], "z_pokedexNumbers": [owner]}

    def forms(self):
        for row in self.db.execute("SELECT *, ordinal AS formIndex FROM pokemonForm"):
            ident, parent = row["id"], row["pokemonID"]
            game, species = self.species[parent]
            values = dict(row, game=game, index=species)
            rels = {"z_pokemon": [parent]}
            for slot in SLOTS:
                rels["z_" + slot + "Ability"] = [self.slots[ident][slot]] if slot in self.slots[ident] else []
            for role in STATS:
                rels["z_" + role] = [(ident, role)] if role in self.stat_roles[ident] else []
            yield ident, self.fields("StoredPokemonForm", values), rels

    def stats(self):
        for row in self.db.execute("SELECT * FROM formStats"):
            yield (row["formID"], row["role"]), self.fields("StoredStats", row), {}

    def numbers(self):
        for owner in self.species:
            values = self.dex[owner]
            attrs = {"z_" + kind: typed_scalar(values.get(kind, -1)) for kind in self.definition["dexKinds"]}
            yield owner, attrs, {"z_pokemon": [owner]}

    def findings(self):
        """Report native equivalents of the scoped legacy dataset and required-edge checks."""
        issues = []

        def issue(code, entity, key, message, severity="error"):
            issues.append({"code": code, "entity": entity, "key": key, "message": message, "severity": severity})

        required_games = set(self.definition["datasetIndex"])
        pokemon_games = {p[0] for p in self.species.values()}
        form_games = {self.species[parent][0] for parent in self.parents.values()}
        for entity, present in (("StoredPokemon", pokemon_games), ("StoredPokemonForm", form_games)):
            for game in sorted(required_games - present):
                issue("missing_dataset", entity, game, "Required generated dataset is absent")
        for owner, (game, species) in self.species.items():
            if not self.children[owner]:
                issue("broken_relationship", "StoredPokemon", canonical_key("StoredPokemon", game, species),
                      "Required relationship z_forms is empty")
        for row in self.db.execute("SELECT id, pokemonID, ordinal, name FROM pokemonForm"):
            game, species = self.species[row["pokemonID"]]
            for missing in set(STATS) - self.stat_roles[row["id"]]:
                issue("broken_relationship", "StoredPokemonForm",
                      canonical_key("StoredPokemonForm", game, species, row["ordinal"], row["name"]),
                      f"Required relationship z_{missing} is empty")
        for entity in ("StoredLocationMap", "StoredLocationPokemon"):
            counts = Counter(key for key, _, _ in self.coexistence_records(entity))
            for key, count in sorted(counts.items()):
                if count > 1:
                    issue("duplicate_stable_key", entity, key,
                          f"Found {count} records with the same stable key", severity="warning")
        return issues


SCOPE = "dataset,pokemon,formsAndStats,pokedexNumbers,abilities,moves,machines,learnsets,evolutions,locations,maps,encounters,items,bagItems,berryDetails"
# SHA-256 of the ordered sqlite_schema tuples in the checked v3 migration fixture.
SCHEMA_SHA256 = "e83cff2eb3b5233c36053be6d7244cbf003e4449e6173109d707e62b6dd3cb2f"


def native_schema(db, expected_identity, expected_generation_id):
    columns = {row[1] for row in db.execute("PRAGMA table_info(catalogMetadata)")}
    if "generationID" not in columns:
        raise ValueError("native metadata is missing the paired generation ID")
    metadata = [tuple(row) for row in db.execute(
        "SELECT format, version, scope, inputIdentity, generationID FROM catalogMetadata"
    )]
    expected = ("PokemonReference", 3, SCOPE, expected_identity, expected_generation_id)
    if metadata != [expected]:
        raise ValueError("native metadata has the wrong format, version, scope or pair identity")
    migrations = [r[0] for r in db.execute("SELECT identifier FROM grdb_migrations ORDER BY rowid")]
    if migrations != ["native-reference-v1", "native-reference-v2", "native-reference-v3"]:
        raise ValueError("native migration history differs from the three reference migrations")
    if [tuple(r) for r in db.execute("PRAGMA integrity_check")] != [("ok",)]:
        raise ValueError("native SQLite integrity check failed")
    broken = db.execute("PRAGMA foreign_key_check").fetchone()
    if broken is not None:
        raise ValueError(f"native foreign-key violation {tuple(broken)!r}")
    ddl = encode([list(row) for row in db.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_schema WHERE name NOT GLOB 'sqlite_*' ORDER BY type, name"
    )])
    if hashlib.sha256(ddl).hexdigest() != SCHEMA_SHA256:
        raise ValueError("native tables, indexes or constraints differ from the reviewed schema")
    return ddl
