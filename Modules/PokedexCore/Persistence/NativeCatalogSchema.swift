import Foundation
import SQLiteData

/// Schema for the standalone, read-only Pokémon reference catalog.
public enum NativeCatalogSchema {
    public static let migrationV1 = "native-reference-v1"
    public static let migrationV2 = "native-reference-v2"
    public static let migrationV3 = "native-reference-v3"
    public static let version = 3
    public static let format = "PokemonReference"
    public static let scope = "dataset,pokemon,formsAndStats,pokedexNumbers,abilities,moves,machines,learnsets,evolutions,locations,maps,encounters,items,bagItems,berryDetails"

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
                throw NativeCatalogError.validation("Regenerate the populated v1 catalog from its reviewed inputs")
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
        migrator.registerMigration(migrationV3) { db in
            let populated = try Bool.fetchOne(db, sql: """
                SELECT EXISTS (SELECT 1 FROM dataset) OR EXISTS (SELECT 1 FROM pokemon)
                    OR EXISTS (SELECT 1 FROM move) OR EXISTS (SELECT 1 FROM evolution)
                """)
            guard populated == false else {
                throw NativeCatalogError.validation("Regenerate the populated v2 catalog from its reviewed inputs")
            }
            try db.execute(sql: """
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
                """)
        }
        return migrator
    }
}

/// Describes a rejected catalog separately from a failure to access its files.
///
/// File-system failures are available through `underlyingError` as their original POSIX error.
/// User-facing descriptions stay independent of filesystem paths.
public enum NativeCatalogError: Error, LocalizedError {
    case validation(String)
    case inputIdentityMismatch(expected: String, observed: String)
    case generationIdentityMismatch(expected: String, observed: String)
    case openFailed(underlying: any Error)

    public var underlyingError: (any Error)? {
        guard case let .openFailed(underlying) = self else { return nil }
        return underlying
    }

    public var errorDescription: String? {
        switch self {
        case .validation(let message): message
        case .inputIdentityMismatch:
            "Native catalog input identity mismatch."
        case .generationIdentityMismatch:
            "Native catalog generation identity mismatch."
        case .openFailed:
            "Cannot open native catalog."
        }
    }

}

@Table("catalogMetadata")
public struct NativeCatalogMetadata: Codable, Equatable, Sendable {
    public let format: String
    public let version: Int
    public let scope: String
    public let inputIdentity: String
    public let generationID: String

    public init(format: String, version: Int, scope: String, inputIdentity: String, generationID: String) {
        self.format = format
        self.version = version
        self.scope = scope
        self.inputIdentity = inputIdentity
        self.generationID = generationID
    }
}

@Table("dataset")
public struct NativeDataset: Codable, Equatable, Sendable {
    public let game: String
    public let databaseIndex: Int

    public init(game: String, databaseIndex: Int) {
        self.game = game
        self.databaseIndex = databaseIndex
    }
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

    public init(
        id: Int, dataset: String, speciesIndex: Int, name: String, canonicalName: String,
        generationIntroduced: Int, overallPrimaryType: String, overallSecondaryType: String?,
        catchRate: Int, levelingRate: String, maleRatio: Double?, eggGroups: String,
        bulbapediaURL: String, pokemonDBURL: String, formCount: Int, spriteName: String
    ) {
        self.id = id
        self.dataset = dataset
        self.speciesIndex = speciesIndex
        self.name = name
        self.canonicalName = canonicalName
        self.generationIntroduced = generationIntroduced
        self.overallPrimaryType = overallPrimaryType
        self.overallSecondaryType = overallSecondaryType
        self.catchRate = catchRate
        self.levelingRate = levelingRate
        self.maleRatio = maleRatio
        self.eggGroups = eggGroups
        self.bulbapediaURL = bulbapediaURL
        self.pokemonDBURL = pokemonDBURL
        self.formCount = formCount
        self.spriteName = spriteName
    }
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

    public init(
        id: Int, pokemonID: Int, ordinal: Int, name: String, familyName: String, species: String,
        pokedexEntry: String, primaryType: String, secondaryType: String?, heightInMeters: Double,
        weightInKilograms: Double, color: String, baseFriendship: Int, baseExperienceYield: Int
    ) {
        self.id = id
        self.pokemonID = pokemonID
        self.ordinal = ordinal
        self.name = name
        self.familyName = familyName
        self.species = species
        self.pokedexEntry = pokedexEntry
        self.primaryType = primaryType
        self.secondaryType = secondaryType
        self.heightInMeters = heightInMeters
        self.weightInKilograms = weightInKilograms
        self.color = color
        self.baseFriendship = baseFriendship
        self.baseExperienceYield = baseExperienceYield
    }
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

    public init(
        formID: Int, role: String, hp: Int, attack: Int, defense: Int,
        specialAttack: Int, specialDefense: Int, speed: Int
    ) {
        self.formID = formID
        self.role = role
        self.hp = hp
        self.attack = attack
        self.defense = defense
        self.specialAttack = specialAttack
        self.specialDefense = specialDefense
        self.speed = speed
    }
}

@Table("pokedexNumber")
public struct NativePokedexNumber: Codable, Equatable, Sendable {
    public let pokemonID: Int
    public let dexKind: String
    public let number: Int

    public init(pokemonID: Int, dexKind: String, number: Int) {
        self.pokemonID = pokemonID
        self.dexKind = dexKind
        self.number = number
    }
}

@Table("ability")
public struct NativeAbility: Codable, Equatable, Sendable {
    public let name: String
    public let canonicalName: String
    public let generationIntroduced: Int
    public let bulbapediaURL: String
    public let pokemonDBURL: String

    public init(
        name: String, canonicalName: String, generationIntroduced: Int,
        bulbapediaURL: String, pokemonDBURL: String
    ) {
        self.name = name
        self.canonicalName = canonicalName
        self.generationIntroduced = generationIntroduced
        self.bulbapediaURL = bulbapediaURL
        self.pokemonDBURL = pokemonDBURL
    }
}

@Table("abilityDescription")
public struct NativeAbilityDescription: Codable, Equatable, Sendable {
    public let abilityName: String
    public let dataset: String
    public let description: String

    public init(abilityName: String, dataset: String, description: String) {
        self.abilityName = abilityName
        self.dataset = dataset
        self.description = description
    }
}

@Table("formAbility")
public struct NativeFormAbility: Codable, Equatable, Sendable {
    public let formID: Int
    public let role: String
    public let abilityName: String

    public init(formID: Int, role: String, abilityName: String) {
        self.formID = formID
        self.role = role
        self.abilityName = abilityName
    }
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

    public init(
        id: Int, dataset: String, moveIndex: Int, name: String, canonicalName: String,
        type: String, category: String, generationIntroduced: Int, accuracy: Int?, power: Int?,
        pp: Int?, maxPP: Int?, priority: Int, moveDescription: String, targetDescription: String,
        targetSelf: Bool, targetAlly1: Bool, targetAlly2: Bool, targetEnemy1: Bool,
        targetEnemy2: Bool, targetEnemy3: Bool, bulbapediaURL: String, pokemonDBURL: String
    ) {
        self.id = id
        self.dataset = dataset
        self.moveIndex = moveIndex
        self.name = name
        self.canonicalName = canonicalName
        self.type = type
        self.category = category
        self.generationIntroduced = generationIntroduced
        self.accuracy = accuracy
        self.power = power
        self.pp = pp
        self.maxPP = maxPP
        self.priority = priority
        self.moveDescription = moveDescription
        self.targetDescription = targetDescription
        self.targetSelf = targetSelf
        self.targetAlly1 = targetAlly1
        self.targetAlly2 = targetAlly2
        self.targetEnemy1 = targetEnemy1
        self.targetEnemy2 = targetEnemy2
        self.targetEnemy3 = targetEnemy3
        self.bulbapediaURL = bulbapediaURL
        self.pokemonDBURL = pokemonDBURL
    }
}

@Table("machine")
public struct NativeMachine: Codable, Equatable, Sendable {
    public let id: Int
    public let dataset: String
    public let type: Int
    public let number: Int
    public let moveID: Int

    public init(id: Int, dataset: String, type: Int, number: Int, moveID: Int) {
        self.id = id
        self.dataset = dataset
        self.type = type
        self.number = number
        self.moveID = moveID
    }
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

    public init(
        id: Int, dataset: String, method: String, level: Int,
        formID: Int, moveID: Int, machineID: Int?
    ) {
        self.id = id
        self.dataset = dataset
        self.method = method
        self.level = level
        self.formID = formID
        self.moveID = moveID
        self.machineID = machineID
    }
}

/// Each row links a breeding entry to one father species. An entry can have zero fathers.
@Table("learnsetFather")
public struct NativeLearnsetFather: Codable, Equatable, Sendable {
    public let entryID: Int
    public let pokemonID: Int

    public init(entryID: Int, pokemonID: Int) {
        self.entryID = entryID
        self.pokemonID = pokemonID
    }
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

    public init(
        id: Int, dataset: String, familyName: String, fromFormID: Int, toFormID: Int,
        methodName: String, methodData: String, conditionName: String?, conditionData: String?,
        conditionName2: String?, conditionData2: String?, moveID: Int?, pokemonID: Int?,
        abilityName: String?, itemDataset: String?, itemName: String?
    ) {
        self.id = id
        self.dataset = dataset
        self.familyName = familyName
        self.fromFormID = fromFormID
        self.toFormID = toFormID
        self.methodName = methodName
        self.methodData = methodData
        self.conditionName = conditionName
        self.conditionData = conditionData
        self.conditionName2 = conditionName2
        self.conditionData2 = conditionData2
        self.moveID = moveID
        self.pokemonID = pokemonID
        self.abilityName = abilityName
        self.itemDataset = itemDataset
        self.itemName = itemName
    }
}

/// Lists an evolution in a form’s family. A stored evolution can belong to zero family lists.
@Table("formEvolution")
public struct NativeFormEvolution: Codable, Equatable, Sendable {
    public let formID: Int
    public let evolutionID: Int

    public init(formID: Int, evolutionID: Int) {
        self.formID = formID
        self.evolutionID = evolutionID
    }
}

@Table("location")
public struct NativeLocation: Codable, Equatable, Sendable {
    public let id: Int
    public let dataset: String
    public let region: String
    public let name: String
    public let canonicalName: String
    public let nameIndex: Int
    public let bulbapediaURL: String?
    public let pokemonDBURL: String?

    public init(
        id: Int, dataset: String, region: String, name: String, canonicalName: String,
        nameIndex: Int, bulbapediaURL: String?, pokemonDBURL: String?
    ) {
        self.id = id
        self.dataset = dataset
        self.region = region
        self.name = name
        self.canonicalName = canonicalName
        self.nameIndex = nameIndex
        self.bulbapediaURL = bulbapediaURL
        self.pokemonDBURL = pokemonDBURL
    }
}

@Table("locationMap")
public struct NativeLocationMap: Codable, Equatable, Sendable {
    public let id: Int
    public let locationID: Int
    public let dataset: String
    public let areaName: String
    public let filename: String

    public init(id: Int, locationID: Int, dataset: String, areaName: String, filename: String) {
        self.id = id
        self.locationID = locationID
        self.dataset = dataset
        self.areaName = areaName
        self.filename = filename
    }
}

@Table("locationPokemon")
public struct NativeLocationPokemon: Codable, Equatable, Sendable {
    public let id: Int
    public let dataset: String
    public let locationID: Int
    public let pokemonID: Int?
    public let detail: String?
    public let area: String
    public let captureMethod: String
    public let encounterCondition: String
    public let encounterRate: String
    public let encounterRateType: String
    public let levelLow: Int
    public let levelHigh: Int?
    public let timeOfDay: String?

    public init(
        id: Int, dataset: String, locationID: Int, pokemonID: Int?, detail: String?, area: String,
        captureMethod: String, encounterCondition: String, encounterRate: String,
        encounterRateType: String, levelLow: Int, levelHigh: Int?, timeOfDay: String?
    ) {
        self.id = id
        self.dataset = dataset
        self.locationID = locationID
        self.pokemonID = pokemonID
        self.detail = detail
        self.area = area
        self.captureMethod = captureMethod
        self.encounterCondition = encounterCondition
        self.encounterRate = encounterRate
        self.encounterRateType = encounterRateType
        self.levelLow = levelLow
        self.levelHigh = levelHigh
        self.timeOfDay = timeOfDay
    }
}

@Table("item")
public struct NativeCatalogItem: Codable, Equatable, Sendable {
    public let id: Int
    public let dataset: String
    public let nameIndex: Int
    public let name: String
    public let canonicalName: String
    public let generationIntroduced: Int
    public let imageName: String
    public let itemType: Int
    public let itemDescription: String
    public let bulbapediaURL: String
    public let pokemonDBURL: String?

    public init(
        id: Int, dataset: String, nameIndex: Int, name: String, canonicalName: String,
        generationIntroduced: Int, imageName: String, itemType: Int, itemDescription: String,
        bulbapediaURL: String, pokemonDBURL: String?
    ) {
        self.id = id
        self.dataset = dataset
        self.nameIndex = nameIndex
        self.name = name
        self.canonicalName = canonicalName
        self.generationIntroduced = generationIntroduced
        self.imageName = imageName
        self.itemType = itemType
        self.itemDescription = itemDescription
        self.bulbapediaURL = bulbapediaURL
        self.pokemonDBURL = pokemonDBURL
    }
}

@Table("bagItemInfo")
public struct NativeBagItemInfo: Codable, Equatable, Sendable {
    public let itemID: Int
    public let itemDescription: String
    public let cost: Int?
    public let sell: Int?
    public let pocket: String?

    public init(itemID: Int, itemDescription: String, cost: Int?, sell: Int?, pocket: String?) {
        self.itemID = itemID
        self.itemDescription = itemDescription
        self.cost = cost
        self.sell = sell
        self.pocket = pocket
    }
}

@Table("berryItemInfo")
public struct NativeBerryItemInfo: Codable, Equatable, Sendable {
    public let itemID: Int
    public let itemDescription: String
    public let firmness: String?
    public let spicy: Int?
    public let dry: Int?
    public let sweet: Int?
    public let bitter: Int?
    public let sour: Int?
    public let sizeInCm: Double

    public init(
        itemID: Int, itemDescription: String, firmness: String?, spicy: Int?, dry: Int?,
        sweet: Int?, bitter: Int?, sour: Int?, sizeInCm: Double
    ) {
        self.itemID = itemID
        self.itemDescription = itemDescription
        self.firmness = firmness
        self.spicy = spicy
        self.dry = dry
        self.sweet = sweet
        self.bitter = bitter
        self.sour = sour
        self.sizeInCm = sizeInCm
    }
}
