//
//  Location.swift
//
//
//  Created by Daniel Byon on 10/17/22.
//

import Foundation

/// A place in the game with maps and external references.
public struct Location: Queryable {
  /// Filter used when fetching location records.
  public typealias Filter = LocationFilter

  /// Name used to identify this location.
  public let name: String
  /// Game or aggregate dataset this entry belongs to.
  public let game: Game
  /// Region containing the location.
  public let region: Region
  /// Map images for this location.
  public let maps: [LocationMap]
  /// Link to the corresponding Bulbapedia article.
  public let bulbapediaURL: URL?
  /// Link to the corresponding Pokémon Database entry.
  public let pokemonDBURL: URL?

  /// Whether an external reference is available.
  public var hasExternalLinks: Bool { bulbapediaURL != nil || pokemonDBURL != nil }

  /// Copies the stored record into a location value.
  public init(result: StoredLocation) {
    self.name = result.name
    self.game = result.game
    self.region = result.region
    self.maps = result.maps.map(LocationMap.init).sorted()
    self.bulbapediaURL = result.bulbapediaURL
    self.pokemonDBURL = result.pokemonDBURL
  }

  /// Combines a location with its maps and optional reference links.
  public init(name: String, game: Game, region: Region, maps: [LocationMap], bulbapediaURL: URL?, pokemonDBURL: URL?) {
    self.name = name
    self.game = game
    self.region = region
    self.maps = maps
    self.bulbapediaURL = bulbapediaURL
    self.pokemonDBURL = pokemonDBURL
  }
}

extension Location: Codable {}

extension Location: Hashable {}
