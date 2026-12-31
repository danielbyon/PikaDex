//
//  AbilityFilter.swift
//
//
//  Created by Daniel Byon on 10/21/22.
//

import CoreData
import Foundation

/// Fetch criteria for ability records.
public struct AbilityFilter: SearchableFilter {
  /// Managed object type returned by this fetch.
  public typealias ResultType = StoredAbility

  /// Initial filter used when the caller supplies none.
  public static var `default`: AbilityFilter { .init(game: .national) }

  /// Game or aggregate dataset this entry belongs to.
  public let game: Game
  /// Search constraint applied to the fetch.
  public var query: SearchQuery

  /// Restricts results to a game and an optional name query.
  public init(game: Game, query: SearchQuery = .empty) {
    self.game = game
    self.query = query
  }

  /// Builds the Core Data request for this filter.
  public func makeFetchRequest() -> NSFetchRequest<StoredAbility> {
    let request: NSFetchRequest<StoredAbility> = StoredAbility.fetchRequest()
    var predicates: [NSPredicate] = []
    if let generation = game.metadata?.generation {
      predicates.append(
        NSPredicate(format: "\(#keyPath(StoredAbility.z_generationIntroduced)) <= %d", generation.rawValue)
      )
    } else {
      assert(game.isNational)
    }

    if !query.isEmpty {
      switch query {
      case .contains(let string):
        predicates.append(
          .init(format: "\(#keyPath(StoredAbility.z_canonicalName)) CONTAINS %@", string.normalizedForSearch)
        )
      case .exact(let string):
        predicates.append(
          .init(format: "\(#keyPath(StoredAbility.z_canonicalName)) == %@", string.normalizedForSearch)
        )
      }
    }

    request.predicate = NSCompoundPredicate(andPredicateWithSubpredicates: predicates)
    request.returnsObjectsAsFaults = false
    request.sortDescriptors = [NSSortDescriptor(key: #keyPath(StoredAbility.z_name), ascending: true)]
    return request
  }
}
