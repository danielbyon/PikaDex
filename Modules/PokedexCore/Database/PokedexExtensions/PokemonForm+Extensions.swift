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
extension StoredPokemonForm: CanonicallyNamed { public var canonicalName: String { pokemon.canonicalName } }

//// MARK: - Identifiable
//extension PokemonForm: Identifiable {
//
//    public var id: String { "\(index) \(formIndex) \(game)" }
//
//}

// MARK: - Computed Properties
extension StoredPokemonForm {
  public var isMainForm: Bool { formIndex == 0 }

  public var hasAbilities: Bool { primaryAbility != nil || secondaryAbility != nil || hiddenAbility != nil }
}

// MARK: - Values
extension StoredPokemonForm {
  public var baseExperienceYield: Int {
    get { Int(z_baseExperienceYield) }
    set { z_baseExperienceYield = Int16(newValue) }
  }
  public var baseFriendship: Int {
    get { Int(z_baseFriendship) }
    set { z_baseFriendship = Int16(newValue) }
  }
  public var color: PokemonColor {
    get { PokemonColor(rawValue: z_color!)! }
    set { z_color = newValue.rawValue }
  }
  public var familyName: String {
    get { z_familyName! }
    set { z_familyName = newValue }
  }
  public var formIndex: Int {
    get { Int(z_formIndex) }
    set {
      z_formIndex = Int16(newValue)
      i_formIndex = Int16(newValue)
    }
  }
  public var game: Game {
    get { Game(rawValue: z_game!)! }
    set {
      z_game = newValue.rawValue
      i_gameIndex = Int16(newValue.databaseIndex)
    }
  }
  public var heightInMeters: Double {
    get { z_heightInMeters }
    set { z_heightInMeters = newValue }
  }
  public var index: Int {
    get { Int(z_index) }
    set { z_index = Int16(newValue) }
  }
  public var name: String {
    get { z_name! }
    set { z_name = newValue }
  }
  public var pokedexEntry: String {
    get { z_pokedexEntry! }
    set { z_pokedexEntry = newValue }
  }
  public var pokemonIndex: Int {
    get { Int(i_pokemonIndex) }
    set { i_pokemonIndex = Int16(newValue) }
  }
  public var primaryType: PokemonType {
    get { PokemonType(rawValue: z_primaryType!)! }
    set { z_primaryType = newValue.rawValue }
  }
  public var secondaryType: PokemonType? {
    get {
      guard let z_secondaryType = z_secondaryType else { return nil }
      return PokemonType(rawValue: z_secondaryType)
    }
    set { z_secondaryType = newValue?.rawValue }
  }
  public var species: String {
    get { z_species! }
    set { z_species = newValue }
  }
  public var weightInKilograms: Double {
    get { z_weightInKilograms }
    set { z_weightInKilograms = newValue }
  }

  public var baseStats: StoredStats {
    get { z_baseStats! }
    set { z_baseStats = newValue }
  }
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
  public var evYield: StoredStats {
    get { z_evYield! }
    set { z_evYield = newValue }
  }
  public var hiddenAbility: StoredAbility? {
    get { z_hiddenAbility }
    set {
      z_hiddenAbility = newValue
      i_hiddenAbilityIndex = Int16(newValue?.index ?? -1)
    }
  }
  public var pokemon: StoredPokemon {
    get { z_pokemon! }
    set { z_pokemon = newValue }
  }
  public var primaryAbility: StoredAbility? {
    get { z_primaryAbility }
    set {
      z_primaryAbility = newValue
      i_primaryAbilityIndex = Int16(newValue?.index ?? -1)
    }
  }
  public var secondaryAbility: StoredAbility? {
    get { z_secondaryAbility }
    set {
      z_secondaryAbility = newValue
      i_secondaryAbilityIndex = Int16(newValue?.index ?? -1)
    }
  }
}
