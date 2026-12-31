//
//  ItemList.swift
//
//
//  Created by Daniel Byon on 10/20/22.
//

import PokedexUI
import SwiftUI

/// A browsable list of item entries.
public struct ItemList: View {
  @Query
  private var items: QueryResults<Item>

  private let game: Game

  /// Search results for the current item query.
  public var body: some View {
    SearchableList(items: items, query: $items.query.toString(), searchPrompt: "Search for an item", id: \.name) {
      item in NavigationLink(value: Route.content(.item(item))) { ItemCell(item: item) }
    }
    .navigationTitle("Items").toolbar { ToolbarItemGroup(placement: .navigationBarLeading) { HomeButton() } }
    .onAppear { $items.wrappedValue = .init(game: game) }
  }

  /// Lists items for the selected game.
  public init(game: Game) { self.game = game }
}

struct ItemList_Previews: PreviewProvider {
  static var previews: some View { PreviewContainer { ItemList(game: .sword) } }
}
