//
//  LocationFilter.swift
//
//
//  Created by Daniel Byon on 10/17/22.
//

import CoreData
import Foundation

/// Fetch criteria for location records.
public struct LocationFilter: SearchableFilter {
  /// Managed object type returned by this fetch.
  public typealias ResultType = StoredLocation

  /// Initial filter used when the caller supplies none.
  public static var `default`: LocationFilter { .init(game: .national) }

  private let predicate: NSPredicate
  /// Search constraint applied to the fetch.
  public var query: SearchQuery

  /// Searches the selected game's locations.
  public init(game: Game, query: SearchQuery = .empty) {
    self.predicate = NSPredicate(format: "z_game == %@", game.rawValue)
    self.query = query
  }

  /// Looks up a location by name, region and game.
  public init(locationName: String, region: Region, game: Game, query: SearchQuery = .empty) {
    self.predicate = NSCompoundPredicate(andPredicateWithSubpredicates: [
      NSPredicate(format: "\(#keyPath(StoredLocation.z_game)) == %@", game.rawValue),
      NSPredicate(format: "\(#keyPath(StoredLocation.z_name)) ==[cdn] %@", locationName),
      NSPredicate(format: "\(#keyPath(StoredLocation.z_region)) == %@", region.rawValue),
    ])
    self.query = query
  }

  /// Finds locations for a species in the selected game.
  public init(pokemonName: String, game: Game, query: SearchQuery = .empty) {
    self.predicate = NSCompoundPredicate(andPredicateWithSubpredicates: [
      NSPredicate(format: "\(#keyPath(StoredLocation.z_game)) == %@", game.rawValue),
      NSPredicate(format: "locationPokemon.z_pokemon == %@", pokemonName),
    ])
    self.query = query
  }

  /// Builds the Core Data request for this filter.
  public func makeFetchRequest() -> NSFetchRequest<StoredLocation> {
    let request: NSFetchRequest<StoredLocation> = StoredLocation.fetchRequest() as NSFetchRequest<StoredLocation>
    var predicates = [predicate]

    if !query.isEmpty {
      switch query {
      case .contains(let string):
        predicates.append(
          .init(format: "\(#keyPath(StoredLocation.z_canonicalName)) CONTAINS %@", string.normalizedForSearch)
        )
      case .exact(let string):
        predicates.append(
          .init(format: "\(#keyPath(StoredLocation.z_canonicalName)) == %@", string.normalizedForSearch)
        )
      }
    }

    request.predicate = NSCompoundPredicate(andPredicateWithSubpredicates: predicates)
    request.relationshipKeyPathsForPrefetching = [#keyPath(StoredLocation.z_maps)]
    request.fetchBatchSize = DatabaseConstants.fetchBatchSize
    //        request.returnsObjectsAsFaults = false
    request.sortDescriptors = [NSSortDescriptor(key: #keyPath(StoredLocation.i_nameIndex), ascending: true)]
    return request
  }
}
