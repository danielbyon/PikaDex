//
//  StoredLocationMap+Extension.swift
//  Pokedex
//
//  Created by Daniel Byon on 6/1/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import CoreData
import Foundation

// MARK: - Values
extension StoredLocationMap {
  // These accessors expect populated records and trap on missing or invalid data.
  // swift-format-ignore: NeverForceUnwrap
  /// Name of the area shown on the map.
  public var areaName: String {
    get { z_areaName! }
    set { z_areaName = newValue }
  }

  // swift-format-ignore: NeverForceUnwrap
  /// Filename of the map image.
  public var filename: String {
    get { z_filename! }
    set { z_filename = newValue }
  }

  // swift-format-ignore: NeverForceUnwrap
  /// Location associated with this record.
  public var location: StoredLocation {
    get { z_location! }
    set { z_location = newValue }
  }
}

//// MARK: Identifiable
//extension LocationMap: Identifiable {
//
//    public var id: String { location.name + location.game.rawValue + areaName + filename }
//
//}
