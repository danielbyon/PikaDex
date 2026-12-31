//
//  MoveFilter.swift
//
//
//  Created by Daniel Byon on 9/29/22.
//

import CoreData
import Foundation

/// Fetch criteria for move records.
public struct MoveFilter: SearchableFilter {
  /// Managed object type returned by this fetch.
  public typealias ResultType = StoredMove

  /// Initial filter used when the caller supplies none.
  public static var `default`: MoveFilter { .init(game: .national) }

  /// Game or aggregate dataset this entry belongs to.
  public let game: Game
  /// Type associated with this move filter entry.
  public let type: PokemonType?
  /// Search constraint applied to the fetch.
  public var query: SearchQuery

  /// Searches moves by game and optional type.
  public init(game: Game, type: PokemonType? = nil, query: SearchQuery = .empty) {
    self.game = game
    self.type = type
    self.query = query
  }

  /// Builds the Core Data request for this filter.
  public func makeFetchRequest() -> NSFetchRequest<StoredMove> {
    let fetchRequest: NSFetchRequest<StoredMove> = StoredMove.fetchRequest()

    var predicates = [NSPredicate(format: "\(#keyPath(StoredMove.z_game)) == %@", game.rawValue)]
    if let type { predicates.append(.init(format: "\(#keyPath(StoredMove.z_type)) == %@", type.rawValue)) }
    if !query.isEmpty {
      switch query {
      case .contains(let string):
        predicates.append(
          .init(format: "\(#keyPath(StoredMove.z_canonicalName)) CONTAINS %@", string.normalizedForSearch)
        )
      case .exact(let string):
        predicates.append(.init(format: "\(#keyPath(StoredMove.z_canonicalName)) == %@", string.normalizedForSearch))
      }
    }
    fetchRequest.predicate = NSCompoundPredicate(andPredicateWithSubpredicates: predicates)

    fetchRequest.sortDescriptors = [NSSortDescriptor(key: #keyPath(StoredMove.z_name), ascending: true)]
    return fetchRequest
  }
}
