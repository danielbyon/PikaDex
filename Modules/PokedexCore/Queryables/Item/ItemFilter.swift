//
//  ItemFilter.swift
//
//
//  Created by Daniel Byon on 10/20/22.
//

import CoreData
import Foundation

/// Fetch criteria for item records.
public struct ItemFilter: SearchableFilter {
  /// Managed object type returned by this fetch.
  public typealias ResultType = StoredItem

  /// Initial filter used when the caller supplies none.
  public static var `default`: ItemFilter { .init(game: .national) }

  /// Game or aggregate dataset this entry belongs to.
  public let game: Game
  /// Search constraint applied to the fetch.
  public var query: SearchQuery

  /// Searches items in the selected game.
  public init(game: Game, query: SearchQuery = .empty) {
    self.game = game
    self.query = query
  }

  /// Builds the Core Data request for this filter.
  public func makeFetchRequest() -> NSFetchRequest<StoredItem> {
    let request: NSFetchRequest<StoredItem> = StoredItem.fetchRequest()

    var predicates = [NSPredicate(format: "\(#keyPath(StoredItem.i_gameIndex)) == %d", game.databaseIndex)]
    if !query.isEmpty {
      switch query {
      case .contains(let string):
        predicates.append(
          .init(format: "\(#keyPath(StoredItem.z_canonicalName)) CONTAINS %@", string.normalizedForSearch)
        )
      case .exact(let string):
        predicates.append(.init(format: "\(#keyPath(StoredItem.z_canonicalName)) == %@", string.normalizedForSearch))
      }
    }

    request.predicate = NSCompoundPredicate(andPredicateWithSubpredicates: predicates)
    request.sortDescriptors = [
      NSSortDescriptor(key: #keyPath(StoredItem.i_nameIndex), ascending: true),
      NSSortDescriptor(key: #keyPath(StoredItem.z_generationIntroduced), ascending: true),
    ]
    request.relationshipKeyPathsForPrefetching = [#keyPath(StoredItem.bagInfo), #keyPath(StoredItem.berryInfo)]
    return request
  }
}
