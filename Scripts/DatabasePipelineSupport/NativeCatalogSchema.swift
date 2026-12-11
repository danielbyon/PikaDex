import SQLiteData

/// Version one stores the five reference families shared by the catalog readers.
public enum NativeCatalogSchema {
    public static let migration = "native-reference-v1"
    public static let format = "PokemonReference"
    public static let scope = "dataset,pokemon,formsAndStats,pokedexNumbers,abilities"

    public static func migrator() -> DatabaseMigrator {
        var migrator = DatabaseMigrator()
        migrator.registerMigration(migration) { db in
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
