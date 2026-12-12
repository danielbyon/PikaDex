import SQLiteData

/// Schema for the standalone, read-only Pokémon reference catalog.
public enum NativeCatalogSchema {
    public static let migrationV1 = "native-reference-v1"
    public static let migrationV2 = "native-reference-v2"
    public static let version = 2
    public static let format = "PokemonReference"
    public static let scope = "dataset,pokemon,formsAndStats,pokedexNumbers,abilities,moves,machines,learnsets,evolutions"

    public static func migrator() -> DatabaseMigrator {
        var migrator = DatabaseMigrator()
        migrator.registerMigration(migrationV1) { db in
            try db.execute(sql: """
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
                CREATE TABLE pokedexNumber (
                    pokemonID INTEGER NOT NULL,
                    dexKind TEXT NOT NULL,
                    number INTEGER NOT NULL,
                    PRIMARY KEY (pokemonID, dexKind),
                    FOREIGN KEY (pokemonID) REFERENCES pokemon(id),
                    CHECK (number >= 0)
                ) STRICT;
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
                CREATE TABLE formAbility (
                    formID INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    abilityName TEXT NOT NULL,
                    PRIMARY KEY (formID, role),
                    FOREIGN KEY (formID) REFERENCES pokemonForm(id),
                    FOREIGN KEY (abilityName) REFERENCES ability(name),
                    CHECK (role IN ('primary','secondary','hidden'))
                ) STRICT;
                CREATE INDEX dexLookup ON pokedexNumber(dexKind, number, pokemonID);
                CREATE INDEX reverseAbility ON formAbility(abilityName, formID);
                CREATE INDEX pokemonSearch ON pokemon(dataset, canonicalName);
                """)
        }
        migrator.registerMigration(migrationV2) { db in
            // The missing families must come from reviewed inputs. Only a fresh v1 schema
            // can advance here. A published v1 catalog must be regenerated in a new file.
            let populated = try Bool.fetchOne(db, sql: """
                SELECT EXISTS (SELECT 1 FROM catalogMetadata) OR EXISTS (SELECT 1 FROM dataset)
                    OR EXISTS (SELECT 1 FROM ability)
                """)
            guard populated == false else {
                throw PipelineError.validation("Regenerate the populated v1 catalog from its reviewed inputs")
            }
            try db.execute(sql: """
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
                """)
        }
        return migrator
    }
}

@Table("catalogMetadata")
public struct NativeCatalogMetadata: Codable, Equatable, Sendable {
    public let format: String
    public let version: Int
    public let scope: String
    public let inputIdentity: String
}

@Table("dataset")
public struct NativeDataset: Codable, Equatable, Sendable {
    public let game: String
    public let databaseIndex: Int
}

@Table("pokemon")
public struct NativePokemon: Codable, Equatable, Sendable {
    public let id: Int
    public let dataset: String
    public let speciesIndex: Int
    public let name: String
    public let canonicalName: String
    public let generationIntroduced: Int
    public let overallPrimaryType: String
    public let overallSecondaryType: String?
    public let catchRate: Int
    public let levelingRate: String
    public let maleRatio: Double?
    public let eggGroups: String
    public let bulbapediaURL: String
    public let pokemonDBURL: String
    public let formCount: Int
    public let spriteName: String
}

@Table("pokemonForm")
public struct NativePokemonForm: Codable, Equatable, Sendable {
    public let id: Int
    public let pokemonID: Int
    public let ordinal: Int
    public let name: String
    public let familyName: String
    public let species: String
    public let pokedexEntry: String
    public let primaryType: String
    public let secondaryType: String?
    public let heightInMeters: Double
    public let weightInKilograms: Double
    public let color: String
    public let baseFriendship: Int
    public let baseExperienceYield: Int
}

@Table("formStats")
public struct NativeFormStats: Codable, Equatable, Sendable {
    public let formID: Int
    public let role: String
    public let hp: Int
    public let attack: Int
    public let defense: Int
    public let specialAttack: Int
    public let specialDefense: Int
    public let speed: Int
}

@Table("pokedexNumber")
public struct NativePokedexNumber: Codable, Equatable, Sendable {
    public let pokemonID: Int
    public let dexKind: String
    public let number: Int
}

@Table("ability")
public struct NativeAbility: Codable, Equatable, Sendable {
    public let name: String
    public let canonicalName: String
    public let generationIntroduced: Int
    public let bulbapediaURL: String
    public let pokemonDBURL: String
}

@Table("abilityDescription")
public struct NativeAbilityDescription: Codable, Equatable, Sendable {
    public let abilityName: String
    public let dataset: String
    public let description: String
}

@Table("formAbility")
public struct NativeFormAbility: Codable, Equatable, Sendable {
    public let formID: Int
    public let role: String
    public let abilityName: String
}

@Table("move")
public struct NativeMove: Codable, Equatable, Sendable {
    public let id: Int
    public let dataset: String
    public let moveIndex: Int
    public let name: String
    public let canonicalName: String
    public let type: String
    public let category: String
    public let generationIntroduced: Int
    public let accuracy: Int?
    public let power: Int?
    public let pp: Int?
    public let maxPP: Int?
    public let priority: Int
    public let moveDescription: String
    public let targetDescription: String
    public let targetSelf: Bool
    public let targetAlly1: Bool
    public let targetAlly2: Bool
    public let targetEnemy1: Bool
    public let targetEnemy2: Bool
    public let targetEnemy3: Bool
    public let bulbapediaURL: String
    public let pokemonDBURL: String
}

@Table("machine")
public struct NativeMachine: Codable, Equatable, Sendable {
    public let id: Int
    public let dataset: String
    public let type: Int
    public let number: Int
    public let moveID: Int
}

/// A National entry uses its National move but can retain a machine from the source game.
@Table("learnsetEntry")
public struct NativeLearnsetEntry: Codable, Equatable, Sendable {
    public let id: Int
    public let dataset: String
    public let method: String
    public let level: Int
    public let formID: Int
    public let moveID: Int
    public let machineID: Int?
}

/// Each row links a breeding entry to one father species. An entry can have zero fathers.
@Table("learnsetFather")
public struct NativeLearnsetFather: Codable, Equatable, Sendable {
    public let entryID: Int
    public let pokemonID: Int
}

/// Both condition slots retain their positions. Item references carry a dataset and name until the catalog includes items.
@Table("evolution")
public struct NativeEvolution: Codable, Equatable, Sendable {
    public let id: Int
    public let dataset: String
    public let familyName: String
    public let fromFormID: Int
    public let toFormID: Int
    public let methodName: String
    public let methodData: String
    public let conditionName: String?
    public let conditionData: String?
    public let conditionName2: String?
    public let conditionData2: String?
    public let moveID: Int?
    public let pokemonID: Int?
    public let abilityName: String?
    public let itemDataset: String?
    public let itemName: String?
}

/// Lists an evolution in a form’s family. A stored evolution can belong to zero family lists.
@Table("formEvolution")
public struct NativeFormEvolution: Codable, Equatable, Sendable {
    public let formID: Int
    public let evolutionID: Int
}
