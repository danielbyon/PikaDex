"""Project move, machine, learnset and evolution rows from either catalog."""

import base64
import sqlite3
from collections import defaultdict
from itertools import groupby

from Scripts.pokemon_reference_projection import SCOPED_INPUTS, legacy_rows, string, typed_scalar

FAMILIES = {
    "StoredMove": "moves",
    "StoredMachine": "machines",
    "StoredLearnsetEntry": "learnsets",
    "StoredEvolution": "evolutions",
}
FORM = "StoredPokemonForm"
MEMBERSHIPS = {"learnsets": "z_learnsetEntries", "evolutions": "z_evolutions"}
MOVE_INPUTS = SCOPED_INPUTS | {
    "Crawlers/Data/Moves.json", "Crawlers/Data/MoveDescriptions.json", "Crawlers/Data/LearnsetLevel3.json",
    "Crawlers/Data/LearnsetMachines3.json", "Crawlers/Data/LearnsetBreeding.json", "Crawlers/Data/LearnsetTutoring3.json",
    "Crawlers/Data/BulbapediaItems.json", "Crawlers/Data/PokemonDBItems.json", "Research/Evolutions.tsv",
    "Research/MoveExternalLinks.tsv", "Research/MoveFormNameMappings.tsv", "Research/TRs.tsv",
}
MOVE_INPUT_PREFIXES = ("Research/PokedexNumbers/", "Research/HMs/", "Research/TMs/")


def stable_key(entity, components):
    return entity + ":" + ".".join(base64.b64encode(v.encode()).decode("ascii") for v in components)


def row_key(definition, entity, attrs, edges):
    return stable_key(entity, (",".join(edges[field[1:]]) if field.startswith("@") else attrs[field]
                               for field in definition["keyComponents"][entity]))


def legacy_move_rows(directory):
    for entity in (*FAMILIES, FORM):
        for key, attrs, edges in legacy_rows(directory, entity):
            yield entity, key, attrs, edges


def write_move_rows(definition, rows, emit):
    """Check schema-v2 keys and emit both streams, including forms with empty lists."""
    games = definition["datasetIndex"]
    for entity, key, attrs, edges in rows:
        game = string(attrs["z_game"])
        if game not in games:
            raise ValueError(f"{entity} {key}: unknown dataset {game!r}")
        has_index = entity in ("StoredMove", "StoredMachine", FORM)
        if has_index and attrs.get("i_gameIndex") != typed_scalar(games[game]):
            raise ValueError(f"{entity} {key}: incorrect database index for {game}")
        if entity == FORM:
            edges = {edge: edges[edge] for edge in MEMBERSHIPS.values()}
        else:
            shape = definition["entities"][entity]
            fields = {k: v for k, v in attrs.items() if k != "i_gameIndex"} if has_index else attrs
            if fields.keys() != set(shape["attributes"]) or edges.keys() != set(shape["relationships"]):
                raise ValueError(f"{entity} {key}: scalar or relationship inventory differs from frozen schema")
        edges = {name: sorted(keys) for name, keys in edges.items()}
        actual_key = row_key(definition, entity, attrs, edges)
        if key != actual_key:
            raise ValueError(f"{entity} {key}: persisted values resolve to {actual_key}")
        if entity == FORM:
            for family, edge in MEMBERSHIPS.items():
                emit(family, game, "relationships", key, {edge: edges[edge]})
        else:
            family = FAMILIES[entity]
            emit(family, game, "records", key, fields)
            emit(family, game, "relationships", key, edges)


def native_move_rows(db, definition):
    """Resolve SQLite foreign keys to domain keys and stream entries grouped by form."""
    db.row_factory = sqlite3.Row
    games = dict(db.execute("SELECT game, databaseIndex FROM dataset"))
    if games != definition["datasetIndex"]:
        raise ValueError("native dataset identities or indices differ from the move projection")
    pokemon = {pid: stable_key("StoredPokemon", map(typed_scalar, (game, index)))
               for pid, game, index in db.execute("SELECT id, dataset, speciesIndex FROM pokemon")}
    forms = {}
    for fid, game, index, ordinal, name in db.execute("""
        SELECT f.id, p.dataset, p.speciesIndex, f.ordinal, f.name
        FROM pokemonForm AS f JOIN pokemon AS p ON p.id = f.pokemonID ORDER BY f.id
    """):
        attrs = {"z_game": typed_scalar(game), "z_index": typed_scalar(index), "z_formIndex": typed_scalar(ordinal),
                 "z_name": typed_scalar(name), "i_gameIndex": typed_scalar(games[game])}
        forms[fid] = row_key(definition, FORM, attrs, {}), attrs

    moves, machines, evolutions = {}, {}, {}
    for row in db.execute("SELECT *, dataset AS game, moveIndex AS 'index' FROM move"):
        attrs = {field: typed_scalar(row[field[2:]]) for field in definition["entities"]["StoredMove"]["attributes"]}
        attrs["i_gameIndex"] = typed_scalar(games[row["game"]])
        key = row_key(definition, "StoredMove", attrs, {})
        moves[row["id"]] = key
        yield "StoredMove", key, attrs, {}
    for row in db.execute("SELECT id, dataset, type, number, moveID FROM machine"):
        mid, game, kind, number, move = row
        attrs = {"z_game": typed_scalar(game), "z_type": typed_scalar(kind), "z_number": typed_scalar(number),
                 "i_gameIndex": typed_scalar(games[game])}
        edges = {"z_move": [moves[move]]}
        key = row_key(definition, "StoredMachine", attrs, edges)
        machines[mid] = key
        yield "StoredMachine", key, attrs, edges
    for row in db.execute("SELECT *, dataset AS game FROM evolution"):
        attrs = {field: typed_scalar(row[field[2:]]) for field in definition["entities"]["StoredEvolution"]["attributes"]}
        item_game, item_name = row["itemDataset"], row["itemName"]
        if (item_game is None) != (item_name is None):
            raise ValueError(f"incomplete deferred item key for evolution {row['id']}")
        edges = {
            "z_from": [forms[row["fromFormID"]][0]], "z_to": [forms[row["toFormID"]][0]],
            "move": [] if row["moveID"] is None else [moves[row["moveID"]]],
            "pokemon": [] if row["pokemonID"] is None else [pokemon[row["pokemonID"]]],
            "ability": [] if row["abilityName"] is None else [stable_key("StoredAbility", [typed_scalar(row["abilityName"])])],
            "item": [] if item_name is None else [stable_key("StoredItem", map(typed_scalar, (item_game, item_name)))],
        }
        key = row_key(definition, "StoredEvolution", attrs, edges)
        evolutions[row["id"]] = key
        yield "StoredEvolution", key, attrs, edges

    memberships = defaultdict(list)
    for fid, eid in db.execute("SELECT formID, evolutionID FROM formEvolution"):
        memberships[fid].append(evolutions[eid])
    # Only the current form's full learnset keys and one entry's fathers are needed.
    entries = db.execute("""
        SELECT e.formID, e.id, e.dataset, e.method, e.level, e.moveID, e.machineID, f.pokemonID
        FROM learnsetEntry AS e LEFT JOIN learnsetFather AS f ON f.entryID = e.id
        ORDER BY e.formID, e.id, f.pokemonID
    """)
    groups = groupby(entries, key=lambda row: row[0])
    group = next(groups, None)
    for fid, (form_key, form_attrs) in forms.items():
        member_keys = []
        if group is not None and group[0] == fid:
            for _, joined in groupby(group[1], key=lambda row: row[1]):
                first = next(joined)
                _, _, game, method, level, move, machine, father = first
                fathers = [] if father is None else [pokemon[father]]
                fathers.extend(pokemon[r[7]] for r in joined)
                attrs = {"z_game": typed_scalar(game), "z_learnsetType": typed_scalar(method), "z_level": typed_scalar(level)}
                edges = {"z_fathers": sorted(fathers), "z_form": [form_key], "z_move": [moves[move]],
                         "z_machine": [] if machine is None else [machines[machine]]}
                key = row_key(definition, "StoredLearnsetEntry", attrs, edges)
                member_keys.append(key)
                yield "StoredLearnsetEntry", key, attrs, edges
            group = next(groups, None)
        yield FORM, form_key, form_attrs, {"z_learnsetEntries": member_keys, "z_evolutions": memberships[fid]}
    if group is not None:
        raise ValueError(f"learnset has unknown owner form {group[0]}")
