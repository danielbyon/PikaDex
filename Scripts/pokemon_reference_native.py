"""Read the partial native SQLite schema using its declared tables and foreign keys."""

import base64
import hashlib
import sqlite3
from collections import defaultdict

from Scripts.pokemon_reference_projection import SLOTS, STATS, encode, put_unique, typed_scalar


def canonical_key(entity, *fields):
    return entity + ":" + ".".join(base64.b64encode(typed_scalar(f).encode()).decode() for f in fields)


class NativeRows:
    """Translate native ownership and roles into the record shape shared by both readers."""

    def __init__(self, db, definition, decimal_strings):
        self.db = db
        self.db.row_factory = sqlite3.Row
        self.definition = definition
        self.decimal_strings = decimal_strings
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
        raise ValueError(f"unknown reference entity {entity}")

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

        def issue(code, entity, key, message):
            issues.append({"code": code, "entity": entity, "key": key, "message": message, "severity": "error"})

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
        return issues


SCOPE = "dataset,pokemon,formsAndStats,pokedexNumbers,abilities,moves,machines,learnsets,evolutions"
# SHA-256 of the ordered sqlite_schema tuples produced by both reviewed migrations.
SCHEMA_SHA256 = "eefd9ae52422201b6588f98f925d3c979da534c87c6d10c2ca2b250d0f174a82"


def native_schema(db, expected_identity):
    metadata = [tuple(row) for row in db.execute("SELECT format, version, scope, inputIdentity FROM catalogMetadata")]
    expected = ("PokemonReference", 2, SCOPE, expected_identity)
    if metadata != [expected]:
        raise ValueError("native metadata has the wrong format, version, projection scope or input identity")
    migrations = [r[0] for r in db.execute("SELECT identifier FROM grdb_migrations ORDER BY rowid")]
    if migrations != ["native-reference-v1", "native-reference-v2"]:
        raise ValueError("native migration history differs from the two reference migrations")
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
