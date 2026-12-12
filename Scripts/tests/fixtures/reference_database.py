"""Create an empty reference database with the reviewed tables, indexes and migrations."""

from pathlib import Path

from Scripts.pokemon_reference_native import SCOPE


def create_reference_database(db, identity, version=2, generation_id="fixture-generation"):
    for number in range(1, version + 1):
        migration = Path(__file__).with_name(f"pokemon-reference-v{number}.sql")
        db.executescript(migration.read_text())
    scopes = {
        1: "dataset,pokemon,formsAndStats,pokedexNumbers,abilities",
        2: "dataset,pokemon,formsAndStats,pokedexNumbers,abilities,moves,machines,learnsets,evolutions",
        3: SCOPE,
    }
    if version == 3:
        db.execute("INSERT INTO catalogMetadata VALUES (?, ?, ?, ?, ?)",
                   ("PokemonReference", version, scopes[version], identity, generation_id))
    else:
        db.execute("INSERT INTO catalogMetadata VALUES (?, ?, ?, ?)",
                   ("PokemonReference", version, scopes[version], identity))
