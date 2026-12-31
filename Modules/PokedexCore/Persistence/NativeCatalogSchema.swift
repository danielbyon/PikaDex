import Foundation
import SQLiteData

/// Schema for the standalone, read-only Pokémon reference catalog.
public enum NativeCatalogSchema {
  /// Identifier for the first catalog migration.
  public static let migrationV1 = "native-reference-v1"
  /// Identifier for the second catalog migration.
  public static let migrationV2 = "native-reference-v2"
  /// Identifier for the third catalog migration.
  public static let migrationV3 = "native-reference-v3"
  /// Version of the native catalog schema.
  public static let version = 3
  /// Format identifier used to interpret this file.
  public static let format = "PokemonReference"
  /// Portion of the catalog covered by this schema.
  public static let scope =
    "dataset,pokemon,formsAndStats,pokedexNumbers,abilities,moves,machines,learnsets,evolutions,locations,maps,encounters,items,bagItems,berryDetails"

  /// Builds the ordered set of migrations for the native catalog.
  public static func migrator() -> DatabaseMigrator {
    var migrator = DatabaseMigrator()
    migrator.registerMigration(migrationV1) { db in
      try db.execute(
        sql: """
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
          """
      )
    }
    migrator.registerMigration(migrationV2) { db in
      // The missing families must come from reviewed inputs. Only a fresh v1 schema
      // can advance here. A published v1 catalog must be regenerated in a new file.
      let populated = try Bool.fetchOne(
        db,
        sql: """
          SELECT EXISTS (SELECT 1 FROM catalogMetadata) OR EXISTS (SELECT 1 FROM dataset)
              OR EXISTS (SELECT 1 FROM ability)
          """,
      )
      guard populated == false else {
        throw NativeCatalogError.validation("Regenerate the populated v1 catalog from its reviewed inputs")
      }
      try db.execute(
        sql: """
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
          """
      )
    }
    migrator.registerMigration(migrationV3) { db in
      let populated = try Bool.fetchOne(
        db,
        sql: """
          SELECT EXISTS (SELECT 1 FROM dataset) OR EXISTS (SELECT 1 FROM pokemon)
              OR EXISTS (SELECT 1 FROM move) OR EXISTS (SELECT 1 FROM evolution)
          """,
      )
      guard populated == false else {
        throw NativeCatalogError.validation("Regenerate the populated v2 catalog from its reviewed inputs")
      }
      try db.execute(
        sql: """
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
          """
      )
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

  /// Original error reported by the failing operation.
  public var underlyingError: (any Error)? {
    guard case .openFailed(let underlying) = self else { return nil }
    return underlying
  }

  /// Description of the catalog failure.
  public var errorDescription: String? {
    switch self {
    case .validation(let message): message
    case .inputIdentityMismatch: "Native catalog input identity mismatch."
    case .generationIdentityMismatch: "Native catalog generation identity mismatch."
    case .openFailed: "Cannot open native catalog."
    }
  }
}

/// Schema and source identity stored with the catalog.
@Table("catalogMetadata")
public struct NativeCatalogMetadata: Codable, Equatable, Sendable {
  /// Format identifier used to interpret this file.
  public let format: String
  /// Version of the native catalog schema.
  public let version: Int
  /// Portion of the catalog covered by this schema.
  public let scope: String
  /// Identifies the source inputs used to generate the catalog.
  public let inputIdentity: String
  /// Identifies the catalog build that produced this data.
  public let generationID: String

  /// Records which schema and generation produced the catalog.
  public init(format: String, version: Int, scope: String, inputIdentity: String, generationID: String) {
    self.format = format
    self.version = version
    self.scope = scope
    self.inputIdentity = inputIdentity
    self.generationID = generationID
  }
}

/// Maps a game identifier to its stable database index.
@Table("dataset")
public struct NativeDataset: Codable, Equatable, Sendable {
  /// Game or aggregate dataset this entry belongs to.
  public let game: String
  /// Persistent dataset ordering key, independent of release order.
  public let databaseIndex: Int

  /// Associates a game with its persistent database index.
  public init(game: String, databaseIndex: Int) {
    self.game = game
    self.databaseIndex = databaseIndex
  }
}

/// Species record for one game dataset.
@Table("pokemon")
public struct NativePokemon: Codable, Equatable, Sendable {
  /// Row identifier within this catalog generation.
  public let id: Int
  /// Identifier of the game or aggregate catalog containing this row.
  public let dataset: String
  /// Species number shared by its forms.
  public let speciesIndex: Int
  /// Name of the catalog entry.
  public let name: String
  /// Normalized name used for catalog searches.
  public let canonicalName: String
  /// First generation in which this entry appears.
  public let generationIntroduced: Int
  /// Primary type recorded at the species level.
  public let overallPrimaryType: String
  /// Secondary type recorded at the species level.
  public let overallSecondaryType: String?
  /// Base capture rate before encounter modifiers.
  public let catchRate: Int
  /// Experience curve used to determine level.
  public let levelingRate: String
  /// Percentage of males, if the species has a gender ratio.
  public let maleRatio: Double?
  /// Breeding groups for this species.
  public let eggGroups: String
  /// Link to the corresponding Bulbapedia article.
  public let bulbapediaURL: String
  /// Link to the corresponding Pokémon Database entry.
  public let pokemonDBURL: String
  /// Number of forms in this species record.
  public let formCount: Int
  /// Asset name of the menu sprite.
  public let spriteName: String

  /// Builds a species row for one dataset.
  public init(
    id: Int,
    dataset: String,
    speciesIndex: Int,
    name: String,
    canonicalName: String,
    generationIntroduced: Int,
    overallPrimaryType: String,
    overallSecondaryType: String?,
    catchRate: Int,
    levelingRate: String,
    maleRatio: Double?,
    eggGroups: String,
    bulbapediaURL: String,
    pokemonDBURL: String,
    formCount: Int,
    spriteName: String,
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

/// A distinct form linked to its parent species.
@Table("pokemonForm")
public struct NativePokemonForm: Codable, Equatable, Sendable {
  /// Row identifier within this catalog generation.
  public let id: Int
  /// Row identifier of the related species.
  public let pokemonID: Int
  /// Position of the form within its species.
  public let ordinal: Int
  /// Name of the catalog entry.
  public let name: String
  /// Name shared by members of the evolutionary family.
  public let familyName: String
  /// Species description from the Pokédex.
  public let species: String
  /// Pokédex text for this form.
  public let pokedexEntry: String
  /// First elemental type.
  public let primaryType: String
  /// Additional elemental type for a dual-type Pokémon.
  public let secondaryType: String?
  /// Height in meters before display conversion.
  public let heightInMeters: Double
  /// Weight in kilograms before display conversion.
  public let weightInKilograms: Double
  /// Pokédex color classification.
  public let color: String
  /// Starting friendship for this form.
  public let baseFriendship: Int
  /// Base experience awarded for defeating this form.
  public let baseExperienceYield: Int

  /// Links a form to its species at the specified position.
  public init(
    id: Int,
    pokemonID: Int,
    ordinal: Int,
    name: String,
    familyName: String,
    species: String,
    pokedexEntry: String,
    primaryType: String,
    secondaryType: String?,
    heightInMeters: Double,
    weightInKilograms: Double,
    color: String,
    baseFriendship: Int,
    baseExperienceYield: Int,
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

/// Stat values for one form and stat role.
@Table("formStats")
public struct NativeFormStats: Codable, Equatable, Sendable {
  /// Row identifier of the related form.
  public let formID: Int
  /// Distinguishes base stats from effort yields.
  public let role: String
  /// Hit points.
  public let hp: Int
  /// Physical attack stat.
  public let attack: Int
  /// Physical defense stat.
  public let defense: Int
  /// Special attack stat.
  public let specialAttack: Int
  /// Special defense stat.
  public let specialDefense: Int
  /// Speed stat used in turn ordering.
  public let speed: Int

  /// Records the six values for one stat role on a form.
  public init(
    formID: Int,
    role: String,
    hp: Int,
    attack: Int,
    defense: Int,
    specialAttack: Int,
    specialDefense: Int,
    speed: Int,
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

/// Species number in a particular Pokédex.
@Table("pokedexNumber")
public struct NativePokedexNumber: Codable, Equatable, Sendable {
  /// Row identifier of the related species.
  public let pokemonID: Int
  /// Pokédex that defines this numbering scheme.
  public let dexKind: String
  /// Species number in this Pokédex.
  public let number: Int

  /// Assigns the species its number in one Pokédex.
  public init(pokemonID: Int, dexKind: String, number: Int) {
    self.pokemonID = pokemonID
    self.dexKind = dexKind
    self.number = number
  }
}

/// Shared ability information across datasets.
@Table("ability")
public struct NativeAbility: Codable, Equatable, Sendable {
  /// Name of the catalog entry.
  public let name: String
  /// Normalized name used for catalog searches.
  public let canonicalName: String
  /// First generation in which this entry appears.
  public let generationIntroduced: Int
  /// Link to the corresponding Bulbapedia article.
  public let bulbapediaURL: String
  /// Link to the corresponding Pokémon Database entry.
  public let pokemonDBURL: String

  /// Defines an ability shared across game datasets.
  public init(
    name: String,
    canonicalName: String,
    generationIntroduced: Int,
    bulbapediaURL: String,
    pokemonDBURL: String,
  ) {
    self.name = name
    self.canonicalName = canonicalName
    self.generationIntroduced = generationIntroduced
    self.bulbapediaURL = bulbapediaURL
    self.pokemonDBURL = pokemonDBURL
  }
}

/// Ability text specific to one dataset.
@Table("abilityDescription")
public struct NativeAbilityDescription: Codable, Equatable, Sendable {
  /// Name linking this record to the corresponding ability.
  public let abilityName: String
  /// Identifier of the game or aggregate catalog containing this row.
  public let dataset: String
  /// Ability text for this game.
  public let description: String

  /// Records the ability text used in one dataset.
  public init(abilityName: String, dataset: String, description: String) {
    self.abilityName = abilityName
    self.dataset = dataset
    self.description = description
  }
}

/// Assignment of an ability to a form's ability slot.
@Table("formAbility")
public struct NativeFormAbility: Codable, Equatable, Sendable {
  /// Row identifier of the related form.
  public let formID: Int
  /// The ability slot on the form.
  public let role: String
  /// Name linking this record to the corresponding ability.
  public let abilityName: String

  /// Assigns an ability to a slot on the form.
  public init(formID: Int, role: String, abilityName: String) {
    self.formID = formID
    self.role = role
    self.abilityName = abilityName
  }
}

/// Move attributes and targeting rules for one dataset.
@Table("move")
public struct NativeMove: Codable, Equatable, Sendable {
  /// Row identifier within this catalog generation.
  public let id: Int
  /// Identifier of the game or aggregate catalog containing this row.
  public let dataset: String
  /// Numeric identifier of a move within its dataset.
  public let moveIndex: Int
  /// Name of the catalog entry.
  public let name: String
  /// Normalized name used for catalog searches.
  public let canonicalName: String
  /// Elemental type of the move.
  public let type: String
  /// Damage class of the move.
  public let category: String
  /// First generation in which this entry appears.
  public let generationIntroduced: Int
  /// Base accuracy recorded for the move.
  public let accuracy: Int?
  /// Base power recorded for the move.
  public let power: Int?
  /// Initial power points for the move.
  public let pp: Int?
  /// Maximum power points after PP upgrades.
  public let maxPP: Int?
  /// Turn order modifier for the move.
  public let priority: Int
  /// Effect text for the move.
  public let moveDescription: String
  /// Description of the move's targeting pattern.
  public let targetDescription: String
  /// Whether the move can target its user.
  public let targetSelf: Bool
  /// Targeting flag for ally position 1.
  public let targetAlly1: Bool
  /// Targeting flag for ally position 2.
  public let targetAlly2: Bool
  /// Targeting flag for opponent position 1.
  public let targetEnemy1: Bool
  /// Targeting flag for opponent position 2.
  public let targetEnemy2: Bool
  /// Targeting flag for opponent position 3.
  public let targetEnemy3: Bool
  /// Link to the corresponding Bulbapedia article.
  public let bulbapediaURL: String
  /// Link to the corresponding Pokémon Database entry.
  public let pokemonDBURL: String

  /// Records a move's battle properties and targeting rules for one dataset.
  public init(
    id: Int,
    dataset: String,
    moveIndex: Int,
    name: String,
    canonicalName: String,
    type: String,
    category: String,
    generationIntroduced: Int,
    accuracy: Int?,
    power: Int?,
    pp: Int?,
    maxPP: Int?,
    priority: Int,
    moveDescription: String,
    targetDescription: String,
    targetSelf: Bool,
    targetAlly1: Bool,
    targetAlly2: Bool,
    targetEnemy1: Bool,
    targetEnemy2: Bool,
    targetEnemy3: Bool,
    bulbapediaURL: String,
    pokemonDBURL: String,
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

/// Catalog row linking a numbered machine to a move.
@Table("machine")
public struct NativeMachine: Codable, Equatable, Sendable {
  /// Row identifier within this catalog generation.
  public let id: Int
  /// Identifier of the game or aggregate catalog containing this row.
  public let dataset: String
  /// Numeric code for the machine category.
  public let type: Int
  /// Number printed on the machine.
  public let number: Int
  /// Row identifier of the related move.
  public let moveID: Int

  /// Links a machine number and category to the move it teaches.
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
  /// Row identifier within this catalog generation.
  public let id: Int
  /// Identifier of the game or aggregate catalog containing this row.
  public let dataset: String
  /// Method by which the form learns the move.
  public let method: String
  /// Level associated with this entry.
  public let level: Int
  /// Row identifier of the related form.
  public let formID: Int
  /// Row identifier of the related move.
  public let moveID: Int
  /// Machine record for a move learned by machine.
  public let machineID: Int?

  /// Records how a form learns a move and any associated machine.
  public init(id: Int, dataset: String, method: String, level: Int, formID: Int, moveID: Int, machineID: Int?) {
    self.id = id
    self.dataset = dataset
    self.method = method
    self.level = level
    self.formID = formID
    self.moveID = moveID
    self.machineID = machineID
  }
}

/// Each row links a breeding entry to one father species.
///
/// An entry can have zero fathers.
@Table("learnsetFather")
public struct NativeLearnsetFather: Codable, Equatable, Sendable {
  /// Row identifier of the related learnset entry.
  public let entryID: Int
  /// Row identifier of the related species.
  public let pokemonID: Int

  /// Links an eligible father species to a breeding entry.
  public init(entryID: Int, pokemonID: Int) {
    self.entryID = entryID
    self.pokemonID = pokemonID
  }
}

/// Both condition slots retain their positions.
///
/// Item references carry a dataset and name until the catalog includes items.
@Table("evolution")
public struct NativeEvolution: Codable, Equatable, Sendable {
  /// Row identifier within this catalog generation.
  public let id: Int
  /// Identifier of the game or aggregate catalog containing this row.
  public let dataset: String
  /// Name shared by members of the evolutionary family.
  public let familyName: String
  /// Form before the evolution.
  public let fromFormID: Int
  /// Form after the evolution.
  public let toFormID: Int
  /// Stored evolution trigger.
  public let methodName: String
  /// Value associated with the evolution trigger.
  public let methodData: String
  /// First evolution condition.
  public let conditionName: String?
  /// Value required by the first condition.
  public let conditionData: String?
  /// Second evolution condition.
  public let conditionName2: String?
  /// Value required by the second condition.
  public let conditionData2: String?
  /// Row identifier of the related move.
  public let moveID: Int?
  /// Row identifier of the related species.
  public let pokemonID: Int?
  /// Name linking this record to the corresponding ability.
  public let abilityName: String?
  /// Dataset containing the referenced item.
  public let itemDataset: String?
  /// Name of the referenced item.
  public let itemName: String?

  /// Records the transition between forms and its ordered conditions.
  public init(
    id: Int,
    dataset: String,
    familyName: String,
    fromFormID: Int,
    toFormID: Int,
    methodName: String,
    methodData: String,
    conditionName: String?,
    conditionData: String?,
    conditionName2: String?,
    conditionData2: String?,
    moveID: Int?,
    pokemonID: Int?,
    abilityName: String?,
    itemDataset: String?,
    itemName: String?,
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

/// Lists an evolution in a form’s family.
///
/// A stored evolution can belong to zero family lists.
@Table("formEvolution")
public struct NativeFormEvolution: Codable, Equatable, Sendable {
  /// Row identifier of the related form.
  public let formID: Int
  /// Row identifier of the related evolution.
  public let evolutionID: Int

  /// Adds an evolution to a form's family list.
  public init(formID: Int, evolutionID: Int) {
    self.formID = formID
    self.evolutionID = evolutionID
  }
}

/// Named location in a particular region and dataset.
@Table("location")
public struct NativeLocation: Codable, Equatable, Sendable {
  /// Row identifier within this catalog generation.
  public let id: Int
  /// Identifier of the game or aggregate catalog containing this row.
  public let dataset: String
  /// Region containing the location.
  public let region: String
  /// Name of the catalog entry.
  public let name: String
  /// Normalized name used for catalog searches.
  public let canonicalName: String
  /// Catalog ordering key for the name.
  public let nameIndex: Int
  /// Link to the corresponding Bulbapedia article.
  public let bulbapediaURL: String?
  /// Link to the corresponding Pokémon Database entry.
  public let pokemonDBURL: String?

  /// Records a location within a region and dataset.
  public init(
    id: Int,
    dataset: String,
    region: String,
    name: String,
    canonicalName: String,
    nameIndex: Int,
    bulbapediaURL: String?,
    pokemonDBURL: String?,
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

/// Map image associated with a catalog location.
@Table("locationMap")
public struct NativeLocationMap: Codable, Equatable, Sendable {
  /// Row identifier within this catalog generation.
  public let id: Int
  /// Row identifier of the related location.
  public let locationID: Int
  /// Identifier of the game or aggregate catalog containing this row.
  public let dataset: String
  /// Name of the area shown on the map.
  public let areaName: String
  /// Filename of the map image.
  public let filename: String

  /// Associates a map image with an area of the location.
  public init(id: Int, locationID: Int, dataset: String, areaName: String, filename: String) {
    self.id = id
    self.locationID = locationID
    self.dataset = dataset
    self.areaName = areaName
    self.filename = filename
  }
}

/// Wild encounter at a catalog location.
@Table("locationPokemon")
public struct NativeLocationPokemon: Codable, Equatable, Sendable {
  /// Row identifier within this catalog generation.
  public let id: Int
  /// Identifier of the game or aggregate catalog containing this row.
  public let dataset: String
  /// Row identifier of the related location.
  public let locationID: Int
  /// Row identifier of the related species.
  public let pokemonID: Int?
  /// Additional information about the encounter.
  public let detail: String?
  /// Part of the location where the encounter occurs.
  public let area: String
  /// How the player encounters this Pokémon.
  public let captureMethod: String
  /// Requirement for this encounter to occur.
  public let encounterCondition: String
  /// Frequency of this encounter.
  public let encounterRate: String
  /// How to interpret the stored encounter rate.
  public let encounterRateType: String
  /// Minimum encounter level, or the negated star count for a raid.
  public let levelLow: Int
  /// Upper bound of the encounter level range.
  public let levelHigh: Int?
  /// Time restriction on this encounter.
  public let timeOfDay: String?

  /// Records the conditions for a wild encounter.
  public init(
    id: Int,
    dataset: String,
    locationID: Int,
    pokemonID: Int?,
    detail: String?,
    area: String,
    captureMethod: String,
    encounterCondition: String,
    encounterRate: String,
    encounterRateType: String,
    levelLow: Int,
    levelHigh: Int?,
    timeOfDay: String?,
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

/// Item record shared by bag and berry details.
@Table("item")
public struct NativeCatalogItem: Codable, Equatable, Sendable {
  /// Row identifier within this catalog generation.
  public let id: Int
  /// Identifier of the game or aggregate catalog containing this row.
  public let dataset: String
  /// Catalog ordering key for the name.
  public let nameIndex: Int
  /// Name of the catalog entry.
  public let name: String
  /// Normalized name used for catalog searches.
  public let canonicalName: String
  /// First generation in which this entry appears.
  public let generationIntroduced: Int
  /// Asset name for the full image.
  public let imageName: String
  /// Category used to select the item's detail record.
  public let itemType: Int
  /// Text shown for the item in this dataset.
  public let itemDescription: String
  /// Link to the corresponding Bulbapedia article.
  public let bulbapediaURL: String
  /// Link to the corresponding Pokémon Database entry.
  public let pokemonDBURL: String?

  /// Registers an item in the dataset and its position in name order.
  public init(
    id: Int,
    dataset: String,
    nameIndex: Int,
    name: String,
    canonicalName: String,
    generationIntroduced: Int,
    imageName: String,
    itemType: Int,
    itemDescription: String,
    bulbapediaURL: String,
    pokemonDBURL: String?,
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

/// Purchase, sale and storage details for a bag item.
@Table("bagItemInfo")
public struct NativeBagItemInfo: Codable, Equatable, Sendable {
  /// Row identifier of the corresponding catalog item.
  public let itemID: Int
  /// Text shown for the item in this dataset.
  public let itemDescription: String
  /// Price paid to buy the item.
  public let cost: Int?
  /// Amount received when selling the item.
  public let sell: Int?
  /// Bag compartment where the item belongs.
  public let pocket: String?

  /// Adds prices and pocket information to a bag item.
  public init(itemID: Int, itemDescription: String, cost: Int?, sell: Int?, pocket: String?) {
    self.itemID = itemID
    self.itemDescription = itemDescription
    self.cost = cost
    self.sell = sell
    self.pocket = pocket
  }
}

/// Size, texture and flavor values for a berry.
@Table("berryItemInfo")
public struct NativeBerryItemInfo: Codable, Equatable, Sendable {
  /// Row identifier of the corresponding catalog item.
  public let itemID: Int
  /// Text shown for the item in this dataset.
  public let itemDescription: String
  /// Texture of the berry.
  public let firmness: String?
  /// Strength of the berry’s spicy flavor.
  public let spicy: Int?
  /// Strength of the berry’s dry flavor.
  public let dry: Int?
  /// Strength of the berry’s sweet flavor.
  public let sweet: Int?
  /// Strength of the berry’s bitter flavor.
  public let bitter: Int?
  /// Strength of the berry’s sour flavor.
  public let sour: Int?
  /// Berry size in centimeters.
  public let sizeInCm: Double

  /// Adds size, firmness and flavor measurements to a berry.
  public init(
    itemID: Int,
    itemDescription: String,
    firmness: String?,
    spicy: Int?,
    dry: Int?,
    sweet: Int?,
    bitter: Int?,
    sour: Int?,
    sizeInCm: Double,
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
