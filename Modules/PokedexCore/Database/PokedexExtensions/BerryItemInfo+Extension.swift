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
  public var firmness: BerryFirmness? {
    get { z_firmness != nil ? BerryFirmness(rawValue: z_firmness!) : nil }
    set { z_firmness = newValue?.rawValue }
  }

  public var itemDescription: String {
    get { z_itemDescription! }
    set { z_itemDescription = newValue }
  }

  public var item: StoredItem {
    get { z_item! }
    set { z_item = newValue }
  }
}
