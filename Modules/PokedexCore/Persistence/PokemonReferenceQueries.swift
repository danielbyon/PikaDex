import Foundation
import SQLiteData

/// Reads from the caller's catalog connection.
///
/// Each operation materializes its values inside one read transaction, including optional roles and
/// dex numbers.
public struct PokemonReferenceQueries: Sendable {
  /// A Pokémon row returned by a typed catalog query.
  public struct PokemonRow: Codable, Equatable, Sendable {
    /// Game or aggregate dataset this entry belongs to.
    public let game: String
    /// Species number shared by its forms.
    public let speciesIndex: Int
    /// Name of the Pokémon entry.
    public let name: String
    /// Game generation for this entry.
    public let generation: Int
    /// First elemental type.
    public let primaryType: String
    /// Additional elemental type for a dual-type Pokémon.
    public let secondaryType: String?
    /// Asset name of the menu sprite.
    public let sprite: String
    /// Species numbers across the available Pokédexes.
    public let numbers: [String: Int]

    /// Combines a species summary with its sprite and Pokédex numbers.
    public init(
      game: String,
      speciesIndex: Int,
      name: String,
      generation: Int,
      primaryType: String,
      secondaryType: String?,
      sprite: String,
      numbers: [String: Int],
    ) {
      self.game = game
      self.speciesIndex = speciesIndex
      self.name = name
      self.generation = generation
      self.primaryType = primaryType
      self.secondaryType = secondaryType
      self.sprite = sprite
      self.numbers = numbers
    }
  }

  /// The six battle statistics stored for a form.
  public struct Stats: Codable, Equatable, Sendable {
    public let hp, attack, defense, specialAttack, specialDefense, speed: Int

    /// Groups all six stat values in one result.
    public init(hp: Int, attack: Int, defense: Int, specialAttack: Int, specialDefense: Int, speed: Int) {
      self.hp = hp
      self.attack = attack
      self.defense = defense
      self.specialAttack = specialAttack
      self.specialDefense = specialDefense
      self.speed = speed
    }
  }

  /// A Pokémon form with its stats and ability slots.
  public struct Form: Codable, Equatable, Sendable {
    /// Position of the form within its species.
    public let ordinal: Int
    /// Name of the form within this species.
    public let name: String
    /// Stats before level, training and nature adjustments.
    public let base: Stats
    /// Effort values awarded for this form.
    public let ev: Stats
    /// Ability names keyed by slot.
    public let slots: [String: String]

    /// Combines form stats, effort yields and ability assignments.
    public init(ordinal: Int, name: String, base: Stats, ev: Stats, slots: [String: String]) {
      self.ordinal = ordinal
      self.name = name
      self.base = base
      self.ev = ev
      self.slots = slots
    }
  }

  /// A form returned by an ability-membership query.
  public struct Member: Codable, Equatable, Sendable {
    /// Game or aggregate dataset this entry belongs to.
    public let game: String
    public let speciesIndex, ordinal: Int
    public let pokemonName, formName, primaryType: String
    /// Additional elemental type for a dual-type Pokémon.
    public let secondaryType: String?
    /// Asset name of the menu sprite.
    public let sprite: String
    /// Species numbers across the available Pokédexes.
    public let numbers: [String: Int]

    /// Identifies a form that has the queried ability.
    public init(
      game: String,
      speciesIndex: Int,
      ordinal: Int,
      pokemonName: String,
      formName: String,
      primaryType: String,
      secondaryType: String?,
      sprite: String,
      numbers: [String: Int],
    ) {
      self.game = game
      self.speciesIndex = speciesIndex
      self.ordinal = ordinal
      self.pokemonName = pokemonName
      self.formName = formName
      self.primaryType = primaryType
      self.secondaryType = secondaryType
      self.sprite = sprite
      self.numbers = numbers
    }
  }

  private let reader: any DatabaseReader

  /// Runs reference queries against the supplied catalog reader.
  public init(reader: any DatabaseReader) { self.reader = reader }

  /// Fetches Pokémon matching a game, Pokédex and search term.
  public func list(game: String, dex: String, search: String) throws -> [PokemonRow] {
    let canonical = search.normalizedForSearch
    return try reader.read { db in
      let rows = try NativePokemon.join(NativePokedexNumber.all) { $0.id.eq($1.pokemonID) }
        .where { $0.dataset.eq(game) && $1.dexKind.eq(dex) && $0.canonicalName.instr(canonical).gt(0) }
        .order { $1.number }.fetchAll(db)
      return try rows.map { pokemon, _ in
        try .init(
          game: pokemon.dataset,
          speciesIndex: pokemon.speciesIndex,
          name: pokemon.name,
          generation: pokemon.generationIntroduced,
          primaryType: pokemon.overallPrimaryType,
          secondaryType: pokemon.overallSecondaryType,
          sprite: pokemon.spriteName,
          numbers: Self.numbers(db, pokemonID: pokemon.id),
        )
      }
    }
  }

  /// Lists the forms of the named species in a game.
  public func forms(game: String, name: String) throws -> [Form] {
    try reader.read { db in
      let rows = try NativePokemonForm.join(NativePokemon.all) { $0.pokemonID.eq($1.id) }
        .where { _, pokemon in pokemon.dataset.eq(game) && pokemon.name.eq(name) }.order { form, _ in form.ordinal }
        .fetchAll(db)
      return try rows.map { form, _ in
        let stats = try NativeFormStats.where { $0.formID.eq(form.id) }.fetchAll(db)
        func block(_ role: String) throws -> Stats {
          guard let row = stats.first(where: { $0.role == role }) else {
            throw NativeCatalogError.validation("Missing \(role) for \(game)/\(name)/\(form.ordinal)")
          }
          return .init(
            hp: row.hp,
            attack: row.attack,
            defense: row.defense,
            specialAttack: row.specialAttack,
            specialDefense: row.specialDefense,
            speed: row.speed,
          )
        }
        let slots = try NativeFormAbility.where { $0.formID.eq(form.id) }.fetchAll(db)
        return try .init(
          ordinal: form.ordinal,
          name: form.name,
          base: block("baseStats"),
          ev: block("evYield"),
          slots: Dictionary(uniqueKeysWithValues: slots.map { ($0.role, $0.abilityName) }),
        )
      }
    }
  }

  /// Looks up the named ability in the catalog.
  public func ability(named name: String) throws -> String {
    try reader.read { db in
      guard let ability = try NativeAbility.where({ $0.name.eq(name) }).fetchOne(db) else {
        throw NativeCatalogError.validation("Missing native ability \(name)")
      }
      return ability.name
    }
  }

  /// Finds forms with the requested ability.
  public func members(game: String, ability: String) throws -> [Member] {
    try reader.read { db in
      let matching = NativeFormAbility.where { $0.abilityName.eq(ability) }.select(\.formID)
      let rows = try NativePokemonForm.where { $0.id.in(matching) }.join(NativePokemon.all) { $0.pokemonID.eq($1.id) }
        .where { _, pokemon in pokemon.dataset.eq(game) }
        .order { form, pokemon in (pokemon.speciesIndex, form.ordinal) }.fetchAll(db)
      return try rows.map { form, pokemon in
        try .init(
          game: pokemon.dataset,
          speciesIndex: pokemon.speciesIndex,
          ordinal: form.ordinal,
          pokemonName: pokemon.name,
          formName: form.name,
          primaryType: form.primaryType,
          secondaryType: form.secondaryType,
          sprite: PokemonImageNameFormatter.menuSpriteName(
            forPokemonName: pokemon.name,
            formName: form.name,
            index: pokemon.speciesIndex,
          ),
          numbers: Self.numbers(db, pokemonID: pokemon.id),
        )
      }
    }
  }

  /// A single form in a particular game.
  ///
  /// The National number can legitimately be zero.
  public struct TypeMatch: Hashable, Sendable {
    /// Game or aggregate dataset this entry belongs to.
    public let game: Game
    public let speciesIndex, ordinal, number: Int
    public let pokemonName, formName: String
    public let primary, secondary: PokemonType

    /// Asset name of the menu sprite.
    public var sprite: String {
      PokemonImageNameFormatter.menuSpriteName(forPokemonName: pokemonName, formName: formName, index: speciesIndex)
    }

    /// Creates a matching form with its display number and type pair.
    public init(
      game: Game,
      speciesIndex: Int,
      ordinal: Int,
      number: Int,
      pokemonName: String,
      formName: String,
      primary: PokemonType,
      secondary: PokemonType,
    ) {
      self.game = game
      self.speciesIndex = speciesIndex
      self.ordinal = ordinal
      self.number = number
      self.pokemonName = pokemonName
      self.formName = formName
      self.primary = primary
      self.secondary = secondary
    }
  }

  /// Keep the left join so a missing National number fails the read instead of hiding a form.
  public func matchingForms(game: Game, primary: PokemonType, secondary: PokemonType) async throws -> [TypeMatch] {
    try await reader.read { db in
      let rows = try NativePokemonForm.join(NativePokemon.all) { $0.pokemonID.eq($1.id) }
        .leftJoin(NativePokedexNumber.all) { _, species, dex in
          species.id.eq(dex.pokemonID) && dex.dexKind.eq("national")
        }
        .where { form, species, _ in
          species.dataset.eq(game.rawValue) && form.primaryType.eq(primary.rawValue)
            && form.secondaryType.eq(secondary.rawValue)
        }
        .order { form, species, _ in (species.speciesIndex, form.ordinal) }
        .select { form, species, dex in
          (
            species.speciesIndex, form.ordinal, dex.number, species.name, form.name, form.primaryType,
            form.secondaryType,
          )
        }
        .fetchAll(db)
      return try rows.map { index, ordinal, number, name, form, first, second in
        guard let number, number >= 0, !name.isEmpty, !form.isEmpty, let first = PokemonType(rawValue: first),
          let second, let second = PokemonType(rawValue: second)
        else {
          throw NativeCatalogError.validation("Incomplete form or National number for \(name) in \(game.rawValue).")
        }
        return TypeMatch(
          game: game,
          speciesIndex: index,
          ordinal: ordinal,
          number: number,
          pokemonName: name,
          formName: form,
          primary: first,
          secondary: second,
        )
      }
    }
  }

  private static func numbers(_ db: Database, pokemonID: Int) throws -> [String: Int] {
    let rows = try NativePokedexNumber.where { $0.pokemonID.eq(pokemonID) }.fetchAll(db)
    return Dictionary(uniqueKeysWithValues: rows.map { ($0.dexKind, $0.number) })
  }
}

/// Typed queries for location, encounter, item, bag and berry records in a reference catalog.
public struct NativeCatalogQueries {
  private let reader: any DatabaseReader

  /// Runs reference queries against the supplied catalog reader.
  public init(reader: any DatabaseReader) { self.reader = reader }

  /// Looks up locations for the selected dataset.
  public func locations(for game: Game) throws -> [NativeLocation] {
    try reader.read { db in
      try NativeLocation.where { $0.dataset.eq(game.rawValue) }.order(by: \.nameIndex).fetchAll(db)
    }
  }

  /// Returns a location's maps in the legacy catalog's area-name order.
  public func maps(for location: NativeLocation) throws -> [NativeLocationMap] {
    try reader.read { db in
      try NativeLocationMap.where { $0.locationID.eq(location.id) && $0.dataset.eq(location.dataset) }
        .order(by: \.areaName).fetchAll(db)
    }
  }

  /// Orders encounter rows by the legacy location query's visible fields.
  public func encounters(at location: NativeLocation) throws -> [NativeLocationPokemon] {
    try reader.read { db in
      let rows = try NativeLocationPokemon.where { $0.locationID.eq(location.id) && $0.dataset.eq(location.dataset) }
        .fetchAll(db)
      let pokemon = try NativePokemon.where { $0.dataset.eq(location.dataset) }.fetchAll(db)
      let names = Dictionary(uniqueKeysWithValues: pokemon.map { ($0.id, $0.name) })
      return rows.sorted {
        if $0.area != $1.area { return $0.area < $1.area }
        if $0.captureMethod != $1.captureMethod { return $0.captureMethod < $1.captureMethod }
        let leftName = $0.pokemonID.flatMap { names[$0] } ?? ""
        let rightName = $1.pokemonID.flatMap { names[$0] } ?? ""
        if leftName != rightName { return leftName < rightName }
        return false
      }
    }
  }

  /// Orders a species' encounters by location name, area and capture method.
  public func encounters(for pokemonID: Int, in game: Game) throws -> [NativeLocationPokemon] {
    try reader.read { db in
      let rows = try NativeLocationPokemon.where { $0.dataset.eq(game.rawValue) && $0.pokemonID.eq(pokemonID) }
        .fetchAll(db)
      let locations = try NativeLocation.where { $0.dataset.eq(game.rawValue) }.fetchAll(db)
      let locationNames = Dictionary(uniqueKeysWithValues: locations.map { ($0.id, $0.name) })
      return rows.sorted {
        let leftName = locationNames[$0.locationID, default: ""]
        let rightName = locationNames[$1.locationID, default: ""]
        if leftName != rightName { return leftName < rightName }
        if $0.area != $1.area { return $0.area < $1.area }
        return $0.captureMethod < $1.captureMethod
      }
    }
  }

  /// Looks up items for the selected dataset.
  public func items(for game: Game) throws -> [NativeCatalogItem] {
    try reader.read { db in
      try NativeCatalogItem.where { $0.dataset.eq(game.rawValue) }.order { ($0.nameIndex, $0.generationIntroduced) }
        .fetchAll(db)
    }
  }

  /// Finds an item by name within a dataset.
  public func item(named name: String, in game: Game) throws -> NativeCatalogItem? {
    try reader.read { db in
      try NativeCatalogItem.where { $0.dataset.eq(game.rawValue) && $0.name.eq(name) }.fetchOne(db)
    }
  }

  /// Fetches bag information for an item.
  public func bagDetails(for itemID: Int) throws -> NativeBagItemInfo? {
    try reader.read { db in try NativeBagItemInfo.where { $0.itemID.eq(itemID) }.fetchOne(db) }
  }

  /// Fetches berry information for an item.
  public func berryDetails(for itemID: Int) throws -> NativeBerryItemInfo? {
    try reader.read { db in try NativeBerryItemInfo.where { $0.itemID.eq(itemID) }.fetchOne(db) }
  }
}
