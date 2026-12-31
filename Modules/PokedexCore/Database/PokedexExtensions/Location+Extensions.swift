//
//  StoredLocation+Extensions.swift
//  Pokedex
//
//  Created by Daniel Byon on 3/11/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import CoreData
import Foundation

// MARK: - Fetch Requests
extension StoredLocation {
  /// Requests all locations for the selected game.
  public static func allFetchRequest(for game: Game) -> NSFetchRequest<StoredLocation> {
    let request: NSFetchRequest<StoredLocation> = StoredLocation.fetchRequest()
    request.predicate = NSPredicate(format: "z_game == %@", game.rawValue)
    commonConfigureRequest(request)
    return request
  }

  /// Finds a location by name and region in the selected game.
  public static func fetchRequest(forName name: String, region: Region, game: Game) -> NSFetchRequest<StoredLocation> {
    let request: NSFetchRequest<StoredLocation> = StoredLocation.fetchRequest()
    request.fetchLimit = 1
    request.predicate = NSPredicate(
      format:
        "z_game == %@ AND \(#keyPath(StoredLocation.z_name)) ==[cdn] %@ AND \(#keyPath(StoredLocation.z_region)) == %@",
      game.rawValue,
      name,
      region.rawValue,
    )
    commonConfigureRequest(request)
    return request
  }

  /// Finds locations where the Pokémon appears in the selected game.
  public static func fetchRequest(for pokemon: StoredPokemon, game: Game) -> NSFetchRequest<StoredLocation> {
    let request: NSFetchRequest<StoredLocation> = StoredLocation.fetchRequest()
    request.fetchBatchSize = DatabaseConstants.fetchBatchSize
    request.predicate = NSPredicate(format: "z_game == %@ AND locationPokemon.z_pokemon == %@", game.rawValue, pokemon)
    commonConfigureRequest(request)
    return request
  }

  private static func commonConfigureRequest(_ request: NSFetchRequest<StoredLocation>) {
    request.relationshipKeyPathsForPrefetching = [#keyPath(StoredLocation.z_maps)]
    request.returnsObjectsAsFaults = false
    request.sortDescriptors = [NSSortDescriptor(key: #keyPath(StoredLocation.i_nameIndex), ascending: true)]
  }
}

// MARK: - CanonicallyNamed
extension StoredLocation: CanonicallyNamed {
  /// Normalized name used for catalog searches.
  public var canonicalName: String { z_canonicalName ?? _missingString }
}

//// MARK: - Identifiable
//extension StoredLocation: Identifiable {
//
//    public var id: String { name + region.rawValue }
//
//}

// MARK: - Values
extension StoredLocation {
  /// Link to the corresponding Bulbapedia article.
  public var bulbapediaURL: URL? {
    get {
      guard let storedBulbapediaURL = z_bulbapediaURL else { return nil }
      return URL(string: storedBulbapediaURL)
    }
    set { z_bulbapediaURL = newValue?.absoluteString }
  }

  // These accessors expect populated records and trap on missing or invalid data.
  // swift-format-ignore: NeverForceUnwrap
  /// Game or aggregate dataset this entry belongs to.
  public var game: Game {
    get { Game(rawValue: z_game!)! }
    set { z_game = newValue.rawValue }
  }

  // swift-format-ignore: NeverForceUnwrap
  /// Name used to identify this location.
  public var name: String {
    get { z_name! }
    set {
      z_name = newValue
      z_canonicalName = newValue.normalizedForSearch
    }
  }

  /// Map images for this location.
  public var maps: [StoredLocationMap] {
    get { (z_maps?.allObjects as? [StoredLocationMap])?.sorted { $0.areaName < $1.areaName } ?? [] }
    set { z_maps = NSSet(array: newValue) }
  }

  /// Link to the corresponding Pokémon Database entry.
  public var pokemonDBURL: URL? {
    get {
      guard let storedPokemonDBURL = z_pokemonDBURL else { return nil }
      return URL(string: storedPokemonDBURL)
    }
    set { z_pokemonDBURL = newValue?.absoluteString }
  }

  // swift-format-ignore: NeverForceUnwrap
  /// Region containing the location.
  public var region: Region {
    get { Region(rawValue: z_region!)! }
    set { z_region = newValue.rawValue }
  }
}
