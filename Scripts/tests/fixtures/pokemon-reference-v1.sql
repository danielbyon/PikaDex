-- Closed v1 catalog schema, including its SQLiteData migration record.
CREATE TABLE ability (
    name TEXT NOT NULL,
    canonicalName TEXT NOT NULL,
    generationIntroduced INTEGER NOT NULL,
    bulbapediaURL TEXT NOT NULL,
    pokemonDBURL TEXT NOT NULL,
    PRIMARY KEY (name)
) STRICT;
CREATE TABLE abilityDescription (
    abilityName TEXT NOT NULL,
    dataset TEXT NOT NULL,
    description TEXT NOT NULL,
    PRIMARY KEY (abilityName, dataset),
    FOREIGN KEY (abilityName) REFERENCES ability(name),
    FOREIGN KEY (dataset) REFERENCES dataset(game)
) STRICT;
CREATE TABLE catalogMetadata (
    format TEXT NOT NULL,
    version INTEGER NOT NULL,
    scope TEXT NOT NULL,
    inputIdentity TEXT NOT NULL,
    PRIMARY KEY (format),
    CHECK (format = 'PokemonReference' AND version = 1 AND length(inputIdentity) > 0)
) STRICT;
CREATE TABLE dataset (
    game TEXT NOT NULL,
    databaseIndex INTEGER NOT NULL,
    PRIMARY KEY (game),
    UNIQUE (databaseIndex)
) STRICT;
CREATE TABLE formAbility (
    formID INTEGER NOT NULL,
    role TEXT NOT NULL,
    abilityName TEXT NOT NULL,
    PRIMARY KEY (formID, role),
    FOREIGN KEY (formID) REFERENCES pokemonForm(id),
    FOREIGN KEY (abilityName) REFERENCES ability(name),
    CHECK (role IN ('primary','secondary','hidden'))
) STRICT;
CREATE TABLE formStats (
    formID INTEGER NOT NULL,
    role TEXT NOT NULL,
    hp INTEGER NOT NULL,
    attack INTEGER NOT NULL,
    defense INTEGER NOT NULL,
    specialAttack INTEGER NOT NULL,
    specialDefense INTEGER NOT NULL,
    speed INTEGER NOT NULL,
    PRIMARY KEY (formID, role),
    FOREIGN KEY (formID) REFERENCES pokemonForm(id),
    CHECK (role IN ('baseStats', 'evYield'))
) STRICT;
CREATE TABLE grdb_migrations (identifier TEXT NOT NULL PRIMARY KEY);
CREATE TABLE pokedexNumber (
    pokemonID INTEGER NOT NULL,
    dexKind TEXT NOT NULL,
    number INTEGER NOT NULL,
    PRIMARY KEY (pokemonID, dexKind),
    FOREIGN KEY (pokemonID) REFERENCES pokemon(id),
    CHECK (number >= 0)
) STRICT;
CREATE TABLE pokemon (
    id INTEGER NOT NULL,
    dataset TEXT NOT NULL,
    speciesIndex INTEGER NOT NULL,
    name TEXT NOT NULL,
    canonicalName TEXT NOT NULL,
    generationIntroduced INTEGER NOT NULL,
    overallPrimaryType TEXT NOT NULL,
    overallSecondaryType TEXT,
    catchRate INTEGER NOT NULL,
    levelingRate TEXT NOT NULL,
    maleRatio REAL,
    eggGroups TEXT NOT NULL,
    bulbapediaURL TEXT NOT NULL,
    pokemonDBURL TEXT NOT NULL,
    formCount INTEGER NOT NULL,
    spriteName TEXT NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (dataset, speciesIndex),
    FOREIGN KEY (dataset) REFERENCES dataset(game),
    CHECK (formCount > 0)
) STRICT;
CREATE TABLE pokemonForm (
    id INTEGER NOT NULL,
    pokemonID INTEGER NOT NULL,
    ordinal INTEGER NOT NULL,
    name TEXT NOT NULL,
    familyName TEXT NOT NULL,
    species TEXT NOT NULL,
    pokedexEntry TEXT NOT NULL,
    primaryType TEXT NOT NULL,
    secondaryType TEXT,
    heightInMeters REAL NOT NULL,
    weightInKilograms REAL NOT NULL,
    color TEXT NOT NULL,
    baseFriendship INTEGER NOT NULL,
    baseExperienceYield INTEGER NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (pokemonID, ordinal),
    UNIQUE (pokemonID, name),
    FOREIGN KEY (pokemonID) REFERENCES pokemon(id),
    CHECK (ordinal >= 0)
) STRICT;
CREATE INDEX dexLookup ON pokedexNumber(dexKind, number, pokemonID);
CREATE INDEX pokemonSearch ON pokemon(dataset, canonicalName);
CREATE INDEX reverseAbility ON formAbility(abilityName, formID);
INSERT INTO grdb_migrations VALUES ('native-reference-v1');
