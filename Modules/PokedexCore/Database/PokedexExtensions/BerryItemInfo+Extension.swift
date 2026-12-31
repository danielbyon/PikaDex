//
//  StoredBerryItemInfo+Extension.swift
//  Pokedex
//
//  Created by Daniel Byon on 4/28/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import CoreData
import Foundation

// MARK: - Fetch Requests
extension StoredBerryItemInfo {}

//// MARK: - Identifiable
//extension StoredBerryItemInfo: Identifiable {
//
//    public var id: String { item.name }
//
//}

// MARK: - Values
extension StoredBerryItemInfo {
  /// Texture of the berry.
  public var firmness: BerryFirmness? {
    get { z_firmness.flatMap { BerryFirmness(rawValue: $0) } }
    set { z_firmness = newValue?.rawValue }
  }

  // These accessors expect populated records and trap on missing or invalid data.
  // swift-format-ignore: NeverForceUnwrap
  /// Text shown for the item in this dataset.
  public var itemDescription: String {
    get { z_itemDescription! }
    set { z_itemDescription = newValue }
  }

  // swift-format-ignore: NeverForceUnwrap
  /// Item associated with this record.
  public var item: StoredItem {
    get { z_item! }
    set { z_item = newValue }
  }
}
