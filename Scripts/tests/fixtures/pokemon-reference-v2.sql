-- Apply to an empty v1 reference schema.
DROP TABLE catalogMetadata;
CREATE TABLE catalogMetadata (
    format TEXT NOT NULL PRIMARY KEY,
    version INTEGER NOT NULL,
    scope TEXT NOT NULL,
    inputIdentity TEXT NOT NULL,
    CHECK (format = 'PokemonReference' AND version = 2 AND length(inputIdentity) > 0),
    CHECK (scope = 'dataset,pokemon,formsAndStats,pokedexNumbers,abilities,moves,machines,learnsets,evolutions')
) STRICT;
CREATE TABLE move (
    id INTEGER PRIMARY KEY,
    dataset TEXT NOT NULL REFERENCES dataset(game),
    moveIndex INTEGER NOT NULL,
    name TEXT NOT NULL,
    canonicalName TEXT NOT NULL,
    type TEXT NOT NULL CHECK (type IN ('Bug','Dark','Dragon','Electric','Fairy','Fighting',
        'Fire','Flying','Ghost','Grass','Ground','Ice','Normal','Poison','Psychic','Rock','Steel','Water')),
    category TEXT NOT NULL CHECK (category IN ('physical','special','status','varies')),
    generationIntroduced INTEGER NOT NULL,
    accuracy INTEGER,
    power INTEGER,
    pp INTEGER,
    maxPP INTEGER,
    priority INTEGER NOT NULL,
    moveDescription TEXT NOT NULL,
    targetDescription TEXT NOT NULL,
    targetSelf INTEGER NOT NULL CHECK (targetSelf IN (0,1)),
    targetAlly1 INTEGER NOT NULL CHECK (targetAlly1 IN (0,1)),
    targetAlly2 INTEGER NOT NULL CHECK (targetAlly2 IN (0,1)),
    targetEnemy1 INTEGER NOT NULL CHECK (targetEnemy1 IN (0,1)),
    targetEnemy2 INTEGER NOT NULL CHECK (targetEnemy2 IN (0,1)),
    targetEnemy3 INTEGER NOT NULL CHECK (targetEnemy3 IN (0,1)),
    bulbapediaURL TEXT NOT NULL,
    pokemonDBURL TEXT NOT NULL,
    UNIQUE (dataset, moveIndex, name),
    UNIQUE (id, dataset)
) STRICT;
CREATE TABLE machine (
    id INTEGER PRIMARY KEY,
    dataset TEXT NOT NULL REFERENCES dataset(game),
    type INTEGER NOT NULL CHECK (type IN (0,1,2)),
    number INTEGER NOT NULL,
    moveID INTEGER NOT NULL,
    UNIQUE (dataset, type, number),
    FOREIGN KEY (moveID, dataset) REFERENCES move(id, dataset)
) STRICT;
CREATE TABLE learnsetEntry (
    id INTEGER PRIMARY KEY,
    dataset TEXT NOT NULL REFERENCES dataset(game),
    method TEXT NOT NULL CHECK (method IN ('Level','Machine','Breeding','Tutoring')),
    level INTEGER NOT NULL,
    formID INTEGER NOT NULL REFERENCES pokemonForm(id),
    moveID INTEGER NOT NULL,
    machineID INTEGER REFERENCES machine(id),
    FOREIGN KEY (moveID, dataset) REFERENCES move(id, dataset),
    CHECK ((method = 'Machine') = (machineID IS NOT NULL)),
    CHECK ((method = 'Level' AND level > 0) OR (method <> 'Level' AND level = 0))
) STRICT;
CREATE TABLE learnsetFather (
    entryID INTEGER NOT NULL REFERENCES learnsetEntry(id),
    pokemonID INTEGER NOT NULL REFERENCES pokemon(id),
    PRIMARY KEY (entryID, pokemonID)
) STRICT;
CREATE TABLE evolution (
    id INTEGER PRIMARY KEY,
    dataset TEXT NOT NULL REFERENCES dataset(game),
    familyName TEXT NOT NULL,
    fromFormID INTEGER NOT NULL REFERENCES pokemonForm(id),
    toFormID INTEGER NOT NULL REFERENCES pokemonForm(id),
    methodName TEXT NOT NULL CHECK (methodName IN ('completeBattlePerformingAction','friendship',
        'levelUp','levelUpHoldingItem','levelUpInArea','levelUpKnowingMove','levelUpWithPartyMember',
        'levelUpWithStats','other','trade','tradeForPokemon','tradeHoldingItem','trainerAction','useItem')),
    methodData TEXT NOT NULL,
    conditionName TEXT CHECK (conditionName IN ('deviceHeldUpsideDown','gender','haveAbility','other',
        'partyMemberType','region','timeOfDay','weather')),
    conditionData TEXT,
    conditionName2 TEXT CHECK (conditionName2 IN ('deviceHeldUpsideDown','gender','haveAbility','other',
        'partyMemberType','region','timeOfDay','weather')),
    conditionData2 TEXT,
    moveID INTEGER,
    pokemonID INTEGER REFERENCES pokemon(id),
    abilityName TEXT REFERENCES ability(name),
    itemDataset TEXT REFERENCES dataset(game),
    itemName TEXT,
    FOREIGN KEY (moveID, dataset) REFERENCES move(id, dataset),
    CHECK ((conditionName IS NULL) = (conditionData IS NULL)),
    CHECK ((conditionName2 IS NULL) = (conditionData2 IS NULL)),
    CHECK ((itemDataset IS NULL) = (itemName IS NULL)),
    CHECK ((methodName IN ('levelUpHoldingItem','tradeHoldingItem','useItem')) = (itemName IS NOT NULL)),
    CHECK ((methodName = 'levelUpKnowingMove') = (moveID IS NOT NULL)),
    CHECK ((methodName IN ('levelUpWithPartyMember','tradeForPokemon')) = (pokemonID IS NOT NULL)),
    CHECK ((conditionName IS 'haveAbility' OR conditionName2 IS 'haveAbility') = (abilityName IS NOT NULL))
) STRICT;
CREATE TABLE formEvolution (
    formID INTEGER NOT NULL REFERENCES pokemonForm(id),
    evolutionID INTEGER NOT NULL REFERENCES evolution(id),
    PRIMARY KEY (formID, evolutionID)
) STRICT;
CREATE INDEX machineByMove ON machine(moveID);
CREATE INDEX learnsetByForm ON learnsetEntry(formID, method, level);
CREATE INDEX learnsetByMove ON learnsetEntry(moveID, method, level);
CREATE INDEX learnsetByMachine ON learnsetEntry(machineID) WHERE machineID IS NOT NULL;
INSERT INTO grdb_migrations VALUES ('native-reference-v2');
