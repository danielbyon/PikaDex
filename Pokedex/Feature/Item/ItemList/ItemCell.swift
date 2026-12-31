//
//  ItemCell.swift
//
//
//  Created by Daniel Byon on 10/20/22.
//

import PokedexUI
import SwiftUI

/// A list row for item details.
public struct ItemCell: View {
  let item: Item

  /// The item sprite alongside its name.
  public var body: some View {
    HStack {
      Sprite(item.spriteName, bundle: .resources, width: 24.0)
      Text(item.name).monospacedBody().multilineTextAlignment(.leading)
    }
    .contentShape(Rectangle())
  }

  /// Displays the selected item in a row.
  public init(item: Item) { self.item = item }
}

struct ItemCell_Previews: PreviewProvider { static var previews: some View { ItemCell(item: .potion) } }
