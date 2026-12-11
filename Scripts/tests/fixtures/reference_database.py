"""Create an empty reference database with the reviewed tables, indexes and migrations."""

from pathlib import Path

from Scripts.pokemon_reference_native import SCOPE


def create_reference_database(db, identity, version=2):
    for number in range(1, version + 1):
        migration = Path(__file__).with_name(f"pokemon-reference-v{number}.sql")
        db.executescript(migration.read_text())
    scope = SCOPE if version == 2 else "dataset,pokemon,formsAndStats,pokedexNumbers,abilities"
    db.execute("INSERT INTO catalogMetadata VALUES (?, ?, ?, ?)", ("PokemonReference", version, scope, identity))
