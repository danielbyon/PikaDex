//
//  StoredBagItemInfo+Extension.swift
//  Pokedex
//
//  Created by Daniel Byon on 4/26/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import CoreData
import Foundation

// MARK: - Fetch Requests
extension StoredBagItemInfo {}

//// MARK: - Identifiable
//extension StoredBagItemInfo: Identifiable {
//
//    public var id: String { item.name }
//
//}

// MARK: - Values
extension StoredBagItemInfo {
  public var itemDescription: String {
    get { z_itemDescription! }
    set { z_itemDescription = newValue }
  }

  public var pocket: Pocket? {
    get { Pocket(rawValue: z_pocket ?? "") }
    set { z_pocket = newValue?.rawValue }
  }

  public var item: StoredItem {
    get { z_item! }
    set { z_item = newValue }
  }
}
