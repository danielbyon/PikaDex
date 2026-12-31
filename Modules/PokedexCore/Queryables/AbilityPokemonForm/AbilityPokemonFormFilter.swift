//
//  AbilityPokemonFormFilter.swift
//
//
//  Created by Daniel Byon on 9/28/22.
//

import CoreData
import Foundation

/// Fetch criteria for ability Pokémon form records.
public struct AbilityPokemonFormFilter: QueryFilter {
  /// Managed object type returned by this fetch.
  public typealias ResultType = StoredPokemonForm

  // The sample data uses fixed literals. An invalid fixture should fail at its declaration.
  // swift-format-ignore: NeverForceUnwrap
  /// Initial filter used when the caller supplies none.
  public static var `default`: AbilityPokemonFormFilter {
    self.init(
      ability: .init(
        generationIntroduced: 3,
        index: 1,
        name: "Blaze",
        descriptions: [:],
        bulbapediaURL: URL(string: "http://bulbapedia.bulbagarden.net/wiki/Blaze_(Ability)")!,
        pokemonDBURL: URL(string: "https://pokemondb.net/ability/blaze")!,
      ),
      game: .national,
    )
  }

  /// Ability to match in either regular slot or the hidden slot.
  public var ability: Ability
  /// Game or aggregate dataset this entry belongs to.
  public var game: Game

  /// Builds the Core Data request for this filter.
  public func makeFetchRequest() -> NSFetchRequest<StoredPokemonForm> {
    let abilityIndex = Int16(ability.index)
    let predicate = NSCompoundPredicate(andPredicateWithSubpredicates: [
      NSPredicate(format: "\(#keyPath(StoredPokemonForm.i_gameIndex)) == %d", game.databaseIndex),
      NSCompoundPredicate(orPredicateWithSubpredicates: [
        NSPredicate(format: "\(#keyPath(StoredPokemonForm.i_primaryAbilityIndex)) == %d", abilityIndex),
        NSPredicate(format: "\(#keyPath(StoredPokemonForm.i_secondaryAbilityIndex)) == %d", abilityIndex),
        NSPredicate(format: "\(#keyPath(StoredPokemonForm.i_hiddenAbilityIndex)) == %d", abilityIndex),
      ]),
    ])
    let fetchRequest: NSFetchRequest<StoredPokemonForm> = StoredPokemonForm.fetchRequest()
    fetchRequest.fetchBatchSize = DatabaseConstants.fetchBatchSize
    fetchRequest.predicate = predicate
    fetchRequest.relationshipKeyPathsForPrefetching = [#keyPath(StoredPokemonForm.z_pokemon)]
    fetchRequest.returnsObjectsAsFaults = false
    fetchRequest.sortDescriptors = [
      NSSortDescriptor(key: #keyPath(StoredPokemonForm.i_pokemonIndex), ascending: true),
      NSSortDescriptor(key: #keyPath(StoredPokemonForm.i_formIndex), ascending: true),
    ]
    return fetchRequest
  }

  /// Selects forms with this ability in the specified game.
  public init(ability: Ability, game: Game) {
    self.ability = ability
    self.game = game
  }
}
