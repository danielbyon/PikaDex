-- SQL body for the native-reference-v3 migration consistency fixture.
DROP TABLE formEvolution;
DROP TABLE evolution;
DROP TABLE catalogMetadata;
CREATE TABLE catalogMetadata (
    format TEXT NOT NULL PRIMARY KEY,
    version INTEGER NOT NULL,
    scope TEXT NOT NULL,
    inputIdentity TEXT NOT NULL,
    generationID TEXT NOT NULL,
    CHECK (format = 'PokemonReference' AND version = 3
        AND length(inputIdentity) > 0 AND length(generationID) > 0),
    CHECK (scope = 'dataset,pokemon,formsAndStats,pokedexNumbers,abilities,moves,machines,learnsets,evolutions,locations,maps,encounters,items,bagItems,berryDetails')
) STRICT;
CREATE TABLE item (
    id INTEGER NOT NULL PRIMARY KEY,
    dataset TEXT NOT NULL REFERENCES dataset(game),
    nameIndex INTEGER NOT NULL CHECK (nameIndex >= 0),
    name TEXT NOT NULL,
    canonicalName TEXT NOT NULL,
    generationIntroduced INTEGER NOT NULL CHECK (generationIntroduced BETWEEN 1 AND 9),
    imageName TEXT NOT NULL,
    itemType INTEGER NOT NULL CHECK (itemType IN (0,1)),
    itemDescription TEXT NOT NULL,
    bulbapediaURL TEXT NOT NULL,
    pokemonDBURL TEXT,
    UNIQUE (dataset, name),
    UNIQUE (id, dataset)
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
    itemDataset TEXT,
    itemName TEXT,
    FOREIGN KEY (moveID, dataset) REFERENCES move(id, dataset),
    FOREIGN KEY (itemDataset, itemName) REFERENCES item(dataset, name),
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
CREATE TABLE location (
    id INTEGER NOT NULL PRIMARY KEY,
    dataset TEXT NOT NULL REFERENCES dataset(game),
    region TEXT NOT NULL,
    name TEXT NOT NULL,
    canonicalName TEXT NOT NULL,
    nameIndex INTEGER NOT NULL CHECK (nameIndex >= 0),
    bulbapediaURL TEXT,
    pokemonDBURL TEXT,
    UNIQUE (id, dataset),
    UNIQUE (dataset, region, name)
) STRICT;
CREATE TABLE locationMap (
    id INTEGER NOT NULL PRIMARY KEY,
    locationID INTEGER NOT NULL,
    dataset TEXT NOT NULL,
    areaName TEXT NOT NULL,
    filename TEXT NOT NULL,
    FOREIGN KEY (locationID, dataset) REFERENCES location(id, dataset)
) STRICT;
CREATE UNIQUE INDEX pokemonByIDDataset ON pokemon(id, dataset);
CREATE TABLE locationPokemon (
    id INTEGER NOT NULL PRIMARY KEY,
    dataset TEXT NOT NULL REFERENCES dataset(game),
    locationID INTEGER NOT NULL,
    pokemonID INTEGER,
    detail TEXT,
    area TEXT NOT NULL,
    captureMethod TEXT NOT NULL,
    encounterCondition TEXT NOT NULL,
    encounterRate TEXT NOT NULL,
    encounterRateType TEXT NOT NULL CHECK (encounterRateType IN ('percent','rarity','unknown')),
    levelLow INTEGER NOT NULL,
    levelHigh INTEGER,
    timeOfDay TEXT,
    FOREIGN KEY (locationID, dataset) REFERENCES location(id, dataset),
    FOREIGN KEY (pokemonID, dataset) REFERENCES pokemon(id, dataset),
    CHECK (levelLow >= -5),
    CHECK (levelHigh IS NULL OR levelHigh >= levelLow),
    CHECK ((encounterRateType = 'unknown') = (encounterRate = ''))
) STRICT;
CREATE TABLE bagItemInfo (
    itemID INTEGER NOT NULL PRIMARY KEY REFERENCES item(id),
    itemDescription TEXT NOT NULL,
    cost INTEGER,
    sell INTEGER,
    pocket TEXT
) STRICT;
CREATE TABLE berryItemInfo (
    itemID INTEGER NOT NULL PRIMARY KEY REFERENCES item(id),
    itemDescription TEXT NOT NULL,
    firmness TEXT,
    spicy INTEGER,
    dry INTEGER,
    sweet INTEGER,
    bitter INTEGER,
    sour INTEGER,
    sizeInCm REAL NOT NULL DEFAULT 0.0
) STRICT;
CREATE INDEX locationByDatasetName ON location(dataset, nameIndex, name, region);
CREATE INDEX locationMapByLocation ON locationMap(locationID, areaName, filename);
CREATE INDEX encounterByLocation ON locationPokemon(dataset, locationID, area, captureMethod, pokemonID, id);
CREATE INDEX encounterByPokemon ON locationPokemon(dataset, pokemonID, locationID, area, captureMethod, id);
CREATE INDEX itemByDatasetName ON item(dataset, nameIndex, generationIntroduced, name);
CREATE INDEX evolutionByItem ON evolution(itemDataset, itemName) WHERE itemName IS NOT NULL;
INSERT INTO grdb_migrations VALUES ('native-reference-v3');
