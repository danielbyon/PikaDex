//
//  LocationMap.swift
//
//
//  Created by Daniel Byon on 10/19/22.
//

import Foundation

/// Map image for an area within a location.
public struct LocationMap {
  /// Name of the area shown on the map.
  public let areaName: String
  /// Filename of the map image.
  public let filename: String
  /// Game or aggregate dataset this entry belongs to.
  public let game: Game

  /// Copies the stored record into a location map value.
  public init(result: StoredLocationMap) {
    areaName = result.areaName
    filename = result.filename
    game = result.location.game
  }
}

extension LocationMap: Codable {}

extension LocationMap: Comparable {
  /// Orders maps by area name.
  public static func < (lhs: LocationMap, rhs: LocationMap) -> Bool { return lhs.areaName < rhs.areaName }
}

extension LocationMap: Hashable {}

extension LocationMap: Identifiable {
  /// Uses `areaName` to identify this value.
  public var id: String { areaName }
}
