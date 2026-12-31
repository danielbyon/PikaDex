//
//  StoredPokemonForm+Extensions.swift
//  Database
//
//  Created by Daniel Byon on 12/18/19.
//  Copyright © 2019 Daniel Byon. All rights reserved.
//

import CoreData
import Foundation

// MARK: - Fetch Requests
extension StoredPokemonForm {
  /// Finds forms with the ability in any slot for the selected game.
  public static func fetchRequest(for ability: StoredAbility, game: Game) -> NSFetchRequest<StoredPokemonForm> {
    let abilityIndex = Int16(ability.index)
    let predicate = NSCompoundPredicate(andPredicateWithSubpredicates: [
      NSPredicate(format: "\(#keyPath(StoredPokemonForm.i_gameIndex)) == %d", game.databaseIndex),
      NSCompoundPredicate(orPredicateWithSubpredicates: [
        NSPredicate(format: "\(#keyPath(StoredPokemonForm.i_primaryAbilityIndex)) == %d", abilityIndex),
        NSPredicate(format: "\(#keyPath(StoredPokemonForm.i_secondaryAbilityIndex)) == %d", abilityIndex),
        NSPredicate(format: "\(#keyPath(StoredPokemonForm.i_hiddenAbilityIndex)) == %d", abilityIndex),
      ]),
    ])
    return makeFetchRequest(with: predicate)
  }

  /// Finds forms matching the given type in either type slot.
  public static func fetchRequest(forType type: PokemonType, game: Game) -> NSFetchRequest<StoredPokemonForm> {
    let predicate = NSPredicate(
      format:
        "\(#keyPath(StoredPokemonForm.z_game)) == %@ AND (\(#keyPath(StoredPokemonForm.z_primaryType)) == %@ OR \(#keyPath(StoredPokemonForm.z_secondaryType)) == %@)",
      game.rawValue,
      type.rawValue,
      type.rawValue,
    )
    return makeFetchRequest(with: predicate)
  }

  /// Finds dual-type forms matching both types in either order.
  public static func fetchRequest(
    forFirstType firstType: PokemonType,
    secondType: PokemonType,
    game: Game,
  ) -> NSFetchRequest<StoredPokemonForm> {
    let predicate = NSCompoundPredicate(andPredicateWithSubpredicates: [
      NSPredicate(format: "\(#keyPath(StoredPokemonForm.z_game)) == %@", game.rawValue),
      NSCompoundPredicate(orPredicateWithSubpredicates: [
        NSCompoundPredicate(andPredicateWithSubpredicates: [
          NSPredicate(format: "\(#keyPath(StoredPokemonForm.z_primaryType)) == %@", firstType.rawValue),
          NSPredicate(format: "\(#keyPath(StoredPokemonForm.z_secondaryType)) == %@", secondType.rawValue),
        ]),
        NSCompoundPredicate(andPredicateWithSubpredicates: [
          NSPredicate(format: "\(#keyPath(StoredPokemonForm.z_primaryType)) == %@", secondType.rawValue),
          NSPredicate(format: "\(#keyPath(StoredPokemonForm.z_secondaryType)) == %@", firstType.rawValue),
        ]),
      ]),
    ])
    return makeFetchRequest(with: predicate)
  }

  /// Requests all forms for the selected game.
  public static func allFetchRequest(for game: Game) -> NSFetchRequest<StoredPokemonForm> {
    let predicate = NSPredicate(format: "\(#keyPath(StoredPokemonForm.i_gameIndex)) == %d", game.databaseIndex)
    let request = makeFetchRequest(with: predicate)
    request.fetchBatchSize = DatabaseConstants.fetchBatchSize
    return request
  }

  private static func makeFetchRequest(with predicate: NSPredicate) -> NSFetchRequest<StoredPokemonForm> {
    let request: NSFetchRequest<StoredPokemonForm> = StoredPokemonForm.fetchRequest()
    request.fetchBatchSize = DatabaseConstants.fetchBatchSize
    request.predicate = predicate
    request.relationshipKeyPathsForPrefetching = [
      #keyPath(StoredPokemonForm.z_pokemon), #keyPath(StoredPokemonForm.z_evolutions),
    ]
    request.returnsObjectsAsFaults = false
    request.sortDescriptors = [
      NSSortDescriptor(key: #keyPath(StoredPokemonForm.i_pokemonIndex), ascending: true),
      NSSortDescriptor(key: #keyPath(StoredPokemonForm.i_formIndex), ascending: true),
    ]
    return request
  }
}

// MARK: - CanonicallyNamed
extension StoredPokemonForm: CanonicallyNamed {
  /// Normalized name used for catalog searches.
  public var canonicalName: String { pokemon.canonicalName }
}

//// MARK: - Identifiable
//extension PokemonForm: Identifiable {
//
//    public var id: String { "\(index) \(formIndex) \(game)" }
//
//}

// MARK: - Computed Properties
extension StoredPokemonForm {
  /// Whether this is the species' default form.
  public var isMainForm: Bool { formIndex == 0 }

  /// Whether abilities are available for this entry.
  public var hasAbilities: Bool { primaryAbility != nil || secondaryAbility != nil || hiddenAbility != nil }
}

// MARK: - Values
extension StoredPokemonForm {
  /// Base experience awarded for defeating this form.
  public var baseExperienceYield: Int {
    get { Int(z_baseExperienceYield) }
    set { z_baseExperienceYield = Int16(newValue) }
  }
  /// Starting friendship for this form.
  public var baseFriendship: Int {
    get { Int(z_baseFriendship) }
    set { z_baseFriendship = Int16(newValue) }
  }
  // These accessors expect populated records and trap on missing or invalid data.
  // swift-format-ignore: NeverForceUnwrap
  /// Pokédex color classification.
  public var color: PokemonColor {
    get { PokemonColor(rawValue: z_color!)! }
    set { z_color = newValue.rawValue }
  }
  // swift-format-ignore: NeverForceUnwrap
  /// Name shared by members of the evolutionary family.
  public var familyName: String {
    get { z_familyName! }
    set { z_familyName = newValue }
  }
  /// Catalog index of this form within its species.
  public var formIndex: Int {
    get { Int(z_formIndex) }
    set {
      z_formIndex = Int16(newValue)
      i_formIndex = Int16(newValue)
    }
  }
  // swift-format-ignore: NeverForceUnwrap
  /// Game or aggregate dataset this entry belongs to.
  public var game: Game {
    get { Game(rawValue: z_game!)! }
    set {
      z_game = newValue.rawValue
      i_gameIndex = Int16(newValue.databaseIndex)
    }
  }
  /// Height in meters before display conversion.
  public var heightInMeters: Double {
    get { z_heightInMeters }
    set { z_heightInMeters = newValue }
  }
  /// Numeric catalog index for this Pokémon form.
  public var index: Int {
    get { Int(z_index) }
    set { z_index = Int16(newValue) }
  }
  // swift-format-ignore: NeverForceUnwrap
  /// Name used to identify this Pokémon form.
  public var name: String {
    get { z_name! }
    set { z_name = newValue }
  }
  // swift-format-ignore: NeverForceUnwrap
  /// Pokédex text for this form.
  public var pokedexEntry: String {
    get { z_pokedexEntry! }
    set { z_pokedexEntry = newValue }
  }
  /// Catalog index of the species this form belongs to.
  public var pokemonIndex: Int {
    get { Int(i_pokemonIndex) }
    set { i_pokemonIndex = Int16(newValue) }
  }
  // swift-format-ignore: NeverForceUnwrap
  /// First elemental type.
  public var primaryType: PokemonType {
    get { PokemonType(rawValue: z_primaryType!)! }
    set { z_primaryType = newValue.rawValue }
  }
  /// Additional elemental type for a dual-type Pokémon.
  public var secondaryType: PokemonType? {
    get {
      guard let storedSecondaryType = z_secondaryType else { return nil }
      return PokemonType(rawValue: storedSecondaryType)
    }
    set { z_secondaryType = newValue?.rawValue }
  }
  // swift-format-ignore: NeverForceUnwrap
  /// Species description from the Pokédex.
  public var species: String {
    get { z_species! }
    set { z_species = newValue }
  }
  /// Weight in kilograms before display conversion.
  public var weightInKilograms: Double {
    get { z_weightInKilograms }
    set { z_weightInKilograms = newValue }
  }

  // swift-format-ignore: NeverForceUnwrap
  /// Stats before level, training and nature adjustments.
  public var baseStats: StoredStats {
    get { z_baseStats! }
    set { z_baseStats = newValue }
  }
  /// Evolution records associated with this form.
  public var evolutions: [StoredEvolution]? {
    get {
      (z_evolutions?.allObjects as? [StoredEvolution])?
        .sorted {
          if $0.from.pokemon.index == $1.from.pokemon.index {
            if $0.from.formIndex == $1.from.formIndex {
              if $0.to.pokemon.index == $1.to.pokemon.index {
                return $0.to.formIndex < $1.to.formIndex
              } else {
                return $0.to.pokemon.index < $1.to.pokemon.index
              }
            } else {
              return $0.from.formIndex < $1.from.formIndex
            }
          } else {
            return $0.from.pokemon.index < $1.from.pokemon.index
          }
        }
    }
    set {
      guard let newValue = newValue else {
        z_evolutions = nil
        return
      }
      z_evolutions = NSSet(array: newValue)
    }
  }
  // swift-format-ignore: NeverForceUnwrap
  /// Effort values awarded for defeating this form.
  public var evYield: StoredStats {
    get { z_evYield! }
    set { z_evYield = newValue }
  }
  /// Ability in the hidden slot.
  public var hiddenAbility: StoredAbility? {
    get { z_hiddenAbility }
    set {
      z_hiddenAbility = newValue
      i_hiddenAbilityIndex = Int16(newValue?.index ?? -1)
    }
  }
  // swift-format-ignore: NeverForceUnwrap
  /// Pokémon associated with this record.
  public var pokemon: StoredPokemon {
    get { z_pokemon! }
    set { z_pokemon = newValue }
  }
  /// Ability in the first regular slot.
  public var primaryAbility: StoredAbility? {
    get { z_primaryAbility }
    set {
      z_primaryAbility = newValue
      i_primaryAbilityIndex = Int16(newValue?.index ?? -1)
    }
  }
  /// Ability in the second regular slot.
  public var secondaryAbility: StoredAbility? {
    get { z_secondaryAbility }
    set {
      z_secondaryAbility = newValue
      i_secondaryAbilityIndex = Int16(newValue?.index ?? -1)
    }
  }
}
