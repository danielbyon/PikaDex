//
//  PokemonFilter.swift
//  Pokedex
//
//  Created by Daniel Byon on 10/19/21.
//  Copyright © 2021 Daniel Byon. All rights reserved.
//

import CoreData
import Foundation

/// Fetch criteria for Pokémon records.
public struct PokemonFilter: SearchableFilter {
  // MARK: Nested Types

  /// Available sort keys for Pokémon.
  public enum SortBy: String, CaseIterable, Codable, Hashable {
    case name
    case number
  }

  private enum CodingKeys: String, CodingKey {
    case game
    case pokedex
    case sortBy
    case sortOrder // query not included
  }

  // MARK: Properties

  /// Managed object type returned by this fetch.
  public typealias ResultType = StoredPokemon

  /// Initial filter used when the caller supplies none.
  public static var `default`: PokemonFilter { .default(for: .national) }

  /// Game or aggregate dataset this entry belongs to.
  public var game: Game
  /// Numbering scheme used for the displayed Pokémon.
  public var pokedex: Pokedex
  /// Field used to order matching Pokémon.
  public var sortBy: SortBy
  /// Direction in which to sort the results.
  public var sortOrder: SortOrder
  /// Search constraint applied to the fetch.
  public var query: SearchQuery

  // MARK: Init

  /// Defines the dataset, numbering scheme, search and sort order.
  public init(
    game: Game,
    pokedex: Pokedex,
    sortBy: SortBy = .number,
    sortOrder: SortOrder = .ascending,
    query: SearchQuery = .empty,
  ) {
    self.game = game
    self.pokedex = pokedex
    self.sortBy = sortBy
    self.sortOrder = sortOrder
    self.query = query
  }

  /// Restores the saved filter from its encoded representation.
  public init(from decoder: Decoder) throws {
    let container = try decoder.container(keyedBy: CodingKeys.self)
    game = try container.decode(Game.self, forKey: .game)
    pokedex = try container.decode(Pokedex.self, forKey: .pokedex)
    sortBy = try container.decode(SortBy.self, forKey: .sortBy)
    sortOrder = try container.decode(SortOrder.self, forKey: .sortOrder)
    query = .empty
  }

  /// Writes the Pokémon filter fields to the supplied encoder.
  public func encode(to encoder: Encoder) throws {
    var container = encoder.container(keyedBy: CodingKeys.self)
    try container.encode(game, forKey: .game)
    try container.encode(pokedex, forKey: .pokedex)
    try container.encode(sortBy, forKey: .sortBy)
    try container.encode(sortOrder, forKey: .sortOrder)
  }

  // MARK: Functions

  /// Initial filter used when the caller supplies none.
  public static func `default`(for game: Game) -> PokemonFilter { .init(game: game, pokedex: game.defaultPokedex) }

  /// Builds the Core Data request for this filter.
  public func makeFetchRequest() -> NSFetchRequest<StoredPokemon> {
    let fetchRequest = StoredPokemon.fetchRequest() as NSFetchRequest<StoredPokemon>

    var predicates = [
      NSPredicate(format: "\(#keyPath(StoredPokemon.i_gameIndex)) == %d", game.databaseIndex),
      NSPredicate(format: "\(pokedex.keyPath) != -1"),
    ]

    if !query.isEmpty {
      switch query {
      case .contains(let string):
        predicates.append(
          .init(format: "\(#keyPath(StoredPokemon.z_canonicalName)) CONTAINS %@", string.normalizedForSearch)
        )
      case .exact(let string):
        predicates.append(
          .init(format: "\(#keyPath(StoredPokemon.z_canonicalName)) == %@", string.normalizedForSearch)
        )
      }
    }

    fetchRequest.predicate = NSCompoundPredicate(andPredicateWithSubpredicates: predicates)

    let ascending = sortOrder == .ascending
    switch sortBy {
    case .number: fetchRequest.sortDescriptors = [NSSortDescriptor(key: pokedex.keyPath, ascending: ascending)]
    case .name:
      fetchRequest.sortDescriptors = [NSSortDescriptor(key: #keyPath(StoredPokemon.z_name), ascending: ascending)]
    }

    fetchRequest.fetchBatchSize = DatabaseConstants.fetchBatchSize
    fetchRequest.relationshipKeyPathsForPrefetching = [#keyPath(StoredPokemon.z_pokedexNumbers)]
    return fetchRequest
  }
}

extension PokemonFilter: Codable {}

extension PokemonFilter: Hashable {}

extension Pokedex {
  fileprivate var keyPath: String {
    switch self {
    case .national: return #keyPath(StoredPokemon.z_pokedexNumbers.z_national)
    case .kanto: return #keyPath(StoredPokemon.z_pokedexNumbers.z_kanto)
    case .johto: return #keyPath(StoredPokemon.z_pokedexNumbers.z_johto)
    case .hoenn: return #keyPath(StoredPokemon.z_pokedexNumbers.z_hoenn)
    case .sinnoh: return #keyPath(StoredPokemon.z_pokedexNumbers.z_sinnoh)
    case .newJohto: return #keyPath(StoredPokemon.z_pokedexNumbers.z_newJohto)
    case .unova: return #keyPath(StoredPokemon.z_pokedexNumbers.z_unova)
    case .newUnova: return #keyPath(StoredPokemon.z_pokedexNumbers.z_newUnova)
    case .centralKalos: return #keyPath(StoredPokemon.z_pokedexNumbers.z_centralKalos)
    case .coastalKalos: return #keyPath(StoredPokemon.z_pokedexNumbers.z_coastalKalos)
    case .mountainKalos: return #keyPath(StoredPokemon.z_pokedexNumbers.z_mountainKalos)
    case .newHoenn: return #keyPath(StoredPokemon.z_pokedexNumbers.z_newHoenn)
    case .alola: return #keyPath(StoredPokemon.z_pokedexNumbers.z_alola)
    case .melemele: return #keyPath(StoredPokemon.z_pokedexNumbers.z_melemele)
    case .akala: return #keyPath(StoredPokemon.z_pokedexNumbers.z_akala)
    case .ulaula: return #keyPath(StoredPokemon.z_pokedexNumbers.z_ulaula)
    case .poni: return #keyPath(StoredPokemon.z_pokedexNumbers.z_poni)
    case .ultraAlola: return #keyPath(StoredPokemon.z_pokedexNumbers.z_ultraAlola)
    case .ultraMelemele: return #keyPath(StoredPokemon.z_pokedexNumbers.z_ultraMelemele)
    case .ultraAkala: return #keyPath(StoredPokemon.z_pokedexNumbers.z_ultraAkala)
    case .ultraUlaula: return #keyPath(StoredPokemon.z_pokedexNumbers.z_ultraUlaula)
    case .ultraPoni: return #keyPath(StoredPokemon.z_pokedexNumbers.z_ultraPoni)
    case .letsGoKanto: return #keyPath(StoredPokemon.z_pokedexNumbers.z_letsGoKanto)
    case .galar: return #keyPath(StoredPokemon.z_pokedexNumbers.z_galar)
    case .isleOfArmor: return #keyPath(StoredPokemon.z_pokedexNumbers.z_isleOfArmor)
    case .crownTundra: return #keyPath(StoredPokemon.z_pokedexNumbers.z_crownTundra)
    case .hisui: return #keyPath(StoredPokemon.z_pokedexNumbers.z_hisui)
    case .paldea: return #keyPath(StoredPokemon.z_pokedexNumbers.z_paldea)
    case .kitakami: return #keyPath(StoredPokemon.z_pokedexNumbers.z_kitakami)
    case .blueberry: return #keyPath(StoredPokemon.z_pokedexNumbers.z_blueberry)
    }
  }
}
